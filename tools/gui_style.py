"""刷取窗口与节点编辑器共用的深色控件样式。"""

from pathlib import Path

_ICONS = (Path(__file__).resolve().parent.parent / "asset" / "gui").as_posix()

DARK_STYLE = """
QWidget { color: #e6e9ef; font-family: 'Microsoft YaHei'; font-size: 14px; }
QMainWindow, QDialog { background: #191c23; }
QPushButton {
    background: #303541; border: 1px solid #484f5d; border-radius: 6px;
    padding: 7px 12px;
}
QPushButton:hover { background: #3b4250; border-color: #6a7485; }
QPushButton:pressed { background: #252b35; }
QPushButton:focus, QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QPlainTextEdit:focus {
    border-color: #9b8ce3;
}
QPushButton:disabled { background: #282c34; border-color: #383d47; color: #7d8490; }
QPushButton[primary="true"] { background: #7966c5; border-color: #8978d3; color: #ffffff; font-weight: 600; }
QPushButton[primary="true"]:hover { background: #8b79d4; }
QPushButton[primary="true"]:disabled { background: #383643; border-color: #454251; color: #85828e; }
QLineEdit, QComboBox, QSpinBox, QListWidget, QPlainTextEdit {
    background: #242831; border: 1px solid #484f5d; border-radius: 6px;
    padding: 6px; selection-background-color: #6657a8; selection-color: #ffffff;
}
QComboBox QAbstractItemView, QMenu {
    background: #292e38; border: 1px solid #515968;
    selection-background-color: #514878; selection-color: #ffffff;
}
QSpinBox::up-button, QSpinBox::down-button { background: #a7b1c0; border: 1px solid #737e8e; width: 17px; }
QSpinBox::up-button:hover, QSpinBox::down-button:hover { background: #c0cad7; }
QSpinBox::up-arrow { image: url("__ICONS__/spin-up.svg"); width: 12px; height: 12px; }
QSpinBox::down-arrow { image: url("__ICONS__/spin-down.svg"); width: 12px; height: 12px; }
QMenu::item { padding: 6px 16px; }
QMenu::item:disabled { color: #7f8793; }
QListWidget::item { padding: 4px; }
QToolTip { background: #353b47; color: #f0f2f6; border: 1px solid #687282; }
""".replace("__ICONS__", _ICONS)
