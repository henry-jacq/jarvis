import QtQuick
import Holodesk

// One-line notice that fades in and out (the persona's reply line).
Rectangle {
    id: toast

    opacity: 0
    visible: opacity > 0.01
    height: 34
    width: Math.min(row.implicitWidth + 32, 680)
    radius: height / 2
    color: Qt.alpha(Theme.color.background, 0.86)
    border.width: 1
    border.color: Qt.alpha(dot.color, 0.6)

    Behavior on opacity { NumberAnimation { duration: Theme.motion.normal } }

    Row {
        id: row
        anchors.centerIn: parent
        spacing: 10

        StatusDot { id: dot; anchors.verticalCenter: parent.verticalCenter }
        HudText {
            id: label
            anchors.verticalCenter: parent.verticalCenter
            width: Math.min(implicitWidth, 620)
        }
    }

    Timer {
        id: hideTimer
        interval: 3500
        onTriggered: toast.opacity = 0
    }

    Connections {
        target: Hud
        function onNoticeShown(text, level) {
            label.text = text
            dot.tone = level
            toast.opacity = 1
            hideTimer.restart()
        }
    }
}
