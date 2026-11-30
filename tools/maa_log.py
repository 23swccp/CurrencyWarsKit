"""服务运行期间清理过期的 MaaFramework 日志归档。"""

from contextlib import contextmanager
from os import scandir, unlink
import re
from stat import S_ISREG
from threading import Event, Thread
from time import time

from service_log import logger as service_logger


ARCHIVE_AGE_SECONDS = 2 * 24 * 60 * 60
ARCHIVE_NAME = re.compile(r"maafw\.bak\.\d{4}\.\d{2}\.\d{2}-\d{2}\.\d{2}\.\d{2}\.\d{1,3}\.log", re.ASCII)
logger = service_logger.getChild(__name__)


def prune_archives(directory, stopped):
    cutoff = time() - ARCHIVE_AGE_SECONDS
    try:
        with scandir(directory) as entries:
            # 防：Windows 枚举期间删除文件时可能跳过剩余条目。
            archives = []
            for entry in entries:
                if stopped.is_set():
                    logger.info("MaaFramework 归档扫描已中止，目录 %s", directory)
                    return
                if ARCHIVE_NAME.fullmatch(entry.name):
                    archives.append(entry)
    except FileNotFoundError:
        # 防：运行期间日志目录可能被移走。
        logger.info("MaaFramework 归档目录 %s 不存在，无归档可清理", directory)
        return
    except OSError as error:
        # 防：日志目录无法访问时仍允许服务正常工作。
        logger.warning("扫描 MaaFramework 日志归档失败，目录 %s，%s: %s", directory, type(error).__name__, error)
        return
    _prune_entries(directory, archives, cutoff, stopped)


def _prune_entries(directory, archives, cutoff, stopped):
    expired = deleted = vanished = failures = 0
    interrupted = False
    for archive in archives:
        # 防：服务停止时不再处理后续归档。
        if stopped.is_set():
            interrupted = True
            break
        try:
            info = archive.stat(follow_symlinks=False)
            # 防：同名目录或链接不是 MaaFramework 生成的归档文件。
            if S_ISREG(info.st_mode) and info.st_mtime < cutoff:
                expired += 1
                unlink(archive.path)
                deleted += 1
        except FileNotFoundError:
            # 防：MaaFramework 自带清理可能已删除同一份归档。
            vanished += 1
        except OSError as error:
            # 防：个别归档被占用或无权限时继续清理其余归档。
            if failures == 0:
                first_failure = (archive.path, type(error).__name__, error.strerror or str(error))
            failures += 1

    outcome = "已中止" if interrupted else "完成"
    summary = (f"MaaFramework 归档清理{outcome}，目录 {directory}，匹配 {len(archives)} 个，过期 {expired} 个，"
               f"删除 {deleted} 个，已不存在 {vanished} 个，失败 {failures} 个")
    if failures:
        logger.warning("%s，首个失败 %s，%s: %s", summary, *first_failure)
    else:
        logger.info("%s", summary)


def _prune_periodically(directory, stopped):
    while not stopped.is_set():
        prune_archives(directory, stopped)
        if stopped.wait(ARCHIVE_AGE_SECONDS):
            return


@contextmanager
def maintain_archives(directory):
    stopped = Event()
    worker = Thread(target=_prune_periodically, args=(directory, stopped), name="maa-log-cleanup", daemon=True)
    try:
        worker.start()
    except RuntimeError as error:
        # 防：系统无法创建清理线程时仍允许服务接管游戏窗口。
        logger.warning("MaaFramework 归档清理线程启动失败，目录 %s，%s: %s", directory, type(error).__name__, error)
        yield
        return
    try:
        yield
    finally:
        stopped.set()
        # 防：磁盘操作暂时阻塞时，归档线程不拖住服务退出。
        worker.join(timeout=1)
        if worker.is_alive():
            logger.warning("服务退出时本轮 MaaFramework 归档清理未结束，目录 %s", directory)
