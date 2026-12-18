import QtQuick
import Holodesk

// Waveform plus a short status line.
Item {
    id: root

    Waveform {
        anchors { left: parent.left; top: parent.top; bottom: parent.bottom; right: status.left; rightMargin: Theme.size.spacing * 2 }
    }

    Column {
        id: status
        anchors { right: parent.right; verticalCenter: parent.verticalCenter }
        spacing: 2

        HudText {
            anchors.right: parent.right
            text: Hud.micLive ? qsTr("Microphone live · level only") : qsTr("Synthetic waveform")
            color: Hud.micLive ? Theme.color.danger : Theme.color.text_dim
            font.pixelSize: Theme.font.size - 2
        }
        HudText {
            anchors.right: parent.right
            text: Theme.name + (Hud.alwaysOnTop ? qsTr(" · pinned") : "")
            color: Theme.color.text_dim
            font.pixelSize: Theme.font.size - 2
        }
    }
}
