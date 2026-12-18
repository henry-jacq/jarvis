import QtQuick
import Holodesk
import "Tones.js" as Tones

// Small rounded label; clickable when something listens to clicked().
Rectangle {
    id: chip

    property string text
    property string tone: "dim"
    signal clicked()

    readonly property color toneColor: Theme.color[Tones.colorKey(tone)]

    implicitWidth: label.implicitWidth + 18
    implicitHeight: 24
    radius: Theme.radius.control
    color: Qt.alpha(toneColor, hover.hovered ? 0.24 : 0.12)
    border.width: 1
    border.color: Qt.alpha(toneColor, 0.55)

    Behavior on color { ColorAnimation { duration: Theme.motion.fast } }

    HudText {
        id: label
        anchors.centerIn: parent
        text: chip.text
        color: chip.toneColor
        font.pixelSize: Theme.font.size - 2
        font.letterSpacing: 1.2
    }

    HoverHandler { id: hover }
    TapHandler { onTapped: chip.clicked() }
}
