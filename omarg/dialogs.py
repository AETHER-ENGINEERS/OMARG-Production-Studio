from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLineEdit,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
)
from .theme import label


def ask(parent, title, items, description=""):
    """Typed native form. Tuples describe choices, numeric ranges or multiline text."""
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    dlg.setMinimumWidth(350)
    layout = QVBoxLayout(dlg)
    layout.setContentsMargins(18, 18, 18, 18)
    layout.setSpacing(13)
    layout.addWidget(label(title, 19, bold=True))
    if description:
        info = label(description, 12)
        info.setWordWrap(True)
        layout.addWidget(info)
    form = QFormLayout()
    form.setSpacing(9)
    readers = {}
    for name, value in items:
        if isinstance(value, list):
            w = QComboBox()
            w.addItems(value)
            read = w.currentText
        elif isinstance(value, tuple):
            if value[0] == "choices":
                w = QComboBox()
                w.addItems(value[1])
                w.setCurrentText(value[2])
                read = w.currentText
            elif value[0] == "text":
                w = QTextEdit()
                w.setPlainText(value[1])
                w.setMaximumHeight(100)
                read = w.toPlainText
            else:
                val, low, high, step = value
                w = QSpinBox() if isinstance(val, int) else QDoubleSpinBox()
                if isinstance(w, QDoubleSpinBox):
                    w.setDecimals(4)
                w.setRange(low, high)
                w.setSingleStep(step)
                w.setValue(val)
                read = w.value
        elif isinstance(value, bool):
            w = QCheckBox()
            w.setChecked(value)
            read = w.isChecked
        else:
            w = QLineEdit(str(value))
            read = w.text
        form.addRow(name, w)
        readers[name] = read
    layout.addLayout(form)
    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
    )
    buttons.accepted.connect(dlg.accept)
    buttons.rejected.connect(dlg.reject)
    layout.addWidget(buttons)
    if dlg.exec() == QDialog.DialogCode.Accepted:
        return {k: fn() for k, fn in readers.items()}


def chosen(items, current):
    return ("choices", list(items), current)
