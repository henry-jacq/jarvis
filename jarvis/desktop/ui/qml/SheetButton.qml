import QtQuick
import Jarvis
import "Tones.js" as Tones

// A large button for the confirmation sheet; glows when it has the keyboard focus.
Rectangle {
    id: button

    property string text
    property string tone: "accent"
    property bool focused: false
    signal clicked()

    readonly property color toneColor: Theme.color[Tones.colorKey(tone)]

    implicitWidth: Math.max(120, label.implicitWidth + 36)
    implicitHeight: 40
    radius: Theme.radius.control
    opacity: enabled ? 1 : 0.5
    color: Qt.alpha(toneColor, focused ? 0.32 : (hover.hovered ? 0.2 : 0.1))
    border.width: focused ? 2 : 1
    border.color: Qt.alpha(toneColor, focused ? 0.95 : 0.5)

    Behavior on color { ColorAnimation { duration: Theme.motion.fast } }

    HudText {
        id: label
        anchors.centerIn: parent
        text: button.text
        color: button.toneColor
        font.letterSpacing: 1.2
        font.weight: button.focused ? Font.DemiBold : Font.Normal
    }

    HoverHandler { id: hover }
    TapHandler { onTapped: if (button.enabled) button.clicked() }
}
