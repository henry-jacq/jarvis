import QtQuick
import Holodesk

// A translucent card inside the glass panel; glows when highlighted.
Rectangle {
    property bool highlighted: false

    radius: Theme.radius.card
    color: Qt.alpha(Theme.color.accent_soft, highlighted ? 0.32 : Theme.opacity.card * 0.3)
    border.width: 1
    border.color: Qt.alpha(highlighted ? Theme.color.accent_glow : Theme.color.panel_border, highlighted ? 0.9 : 0.22)

    Behavior on color { ColorAnimation { duration: Theme.motion.fast } }
    Behavior on border.color { ColorAnimation { duration: Theme.motion.fast } }
}
