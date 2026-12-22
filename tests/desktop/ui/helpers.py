"""Reading and clicking the real QML, offscreen."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtQml import QQmlExpression, qmlContext
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QTest


def items(stack, name: str) -> list[QQuickItem]:  # noqa: ANN001
    """Items named `name`, delegates included (Repeater delegates aren't QObject children)."""
    found: list[QQuickItem] = []
    pending = [stack.window.contentItem()]
    while pending:
        item = pending.pop()
        if item.objectName() == name:
            found.append(item)
        pending.extend(item.childItems())
    return found


def plain_text(item: QQuickItem) -> bool:
    """Whether a Text item draws its text literally (Text.PlainText)."""
    # PySide has no converter for Text's own enum, so QML compares it.
    value, _undefined = QQmlExpression(qmlContext(item), item, "textFormat === Text.PlainText").evaluate()
    return value is True


def shown_window(stack):  # noqa: ANN001, ANN201
    """Give the offscreen window its open size, so items can be clicked."""
    theme = stack.theme.theme
    stack.window.resize(round(theme.size.panel_width + 2 * theme.glow.margin),
                        round(theme.size.panel_height + 2 * theme.glow.margin))
    stack.window.show()
    return stack


def click(stack, item: QQuickItem, x: float | None = None, y: float | None = None) -> None:  # noqa: ANN001
    """A real left click on `item` (its centre by default)."""
    at = item.mapToScene(QPointF(item.width() / 2 if x is None else x, item.height() / 2 if y is None else y))
    QTest.mouseClick(stack.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     QPoint(round(at.x()), round(at.y())))
