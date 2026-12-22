import QtQuick
import QtQuick.Window
import Jarvis

// Title, panel tabs and window controls. Drag anywhere empty to move the window.
Item {
    id: root

    // Room kept on the left for the orb, which Main.qml draws on top.
    property real orbSpace: 100

    DragHandler {
        target: null
        onActiveChanged: if (active) root.Window.window.startSystemMove()
    }

    Column {
        id: titleBlock
        anchors { left: parent.left; leftMargin: root.orbSpace; verticalCenter: parent.verticalCenter }
        spacing: 2

        HudText {
            objectName: "title"
            text: "JARVIS"
            font.pixelSize: Theme.font.size + 7
            font.letterSpacing: 4
            font.weight: Font.DemiBold
        }
        Row {
            spacing: 8
            HudText {
                objectName: "subtitle"
                text: "HOLODESK"
                color: Theme.color.text_dim
                font.pixelSize: Theme.font.size - 3
                font.letterSpacing: 2.5
                anchors.verticalCenter: parent.verticalCenter
            }
            HudText {
                text: "·"
                color: Theme.color.text_dim
                anchors.verticalCenter: parent.verticalCenter
            }
            HudText {
                text: Hud.listening ? qsTr("Listening…") : qsTr("Standing by")
                color: Hud.listening ? Theme.color.accent_glow : Theme.color.text_dim
                font.pixelSize: Theme.font.size - 1
                font.letterSpacing: 1.5
                anchors.verticalCenter: parent.verticalCenter
            }
        }
    }

    Row {
        id: tabs
        anchors { left: titleBlock.right; leftMargin: Theme.size.spacing * 2.5; verticalCenter: parent.verticalCenter }
        spacing: Theme.size.spacing * 0.4

        Repeater {
            model: Hud.panelTitles

            Item {
                id: tab
                required property int index
                required property string modelData
                readonly property bool current: Hud.panelIndex === index

                width: label.implicitWidth + Theme.size.spacing * 1.6
                height: 36

                HudText {
                    id: label
                    anchors.centerIn: parent
                    text: (tab.index + 1) + "  " + tab.modelData
                    color: tab.current ? Theme.color.text : (tabHover.hovered ? Theme.color.accent_glow : Theme.color.text_dim)
                    font.letterSpacing: 1
                    Behavior on color { ColorAnimation { duration: Theme.motion.fast } }
                }
                Rectangle {
                    anchors { bottom: parent.bottom; horizontalCenter: parent.horizontalCenter }
                    width: tab.current ? parent.width - Theme.size.spacing : 0
                    height: 2
                    radius: 1
                    color: Theme.color.accent_glow
                    Behavior on width { NumberAnimation { duration: Theme.motion.normal; easing.type: Easing.OutCubic } }
                }
                HoverHandler { id: tabHover }
                TapHandler { onTapped: Hud.showPanel(Hud.panels[tab.index]) }
            }
        }
    }

    // What needs attention, on its own line so it never covers the tabs.
    Row {
        anchors { right: parent.right; rightMargin: Theme.size.spacing * 1.5; bottom: parent.bottom; bottomMargin: 1 }
        spacing: Theme.size.spacing * 0.5

        Chip { objectName: "listeningChip"; visible: Hud.voiceListening && !Hud.micLive; text: qsTr("LISTENING"); tone: "accent" }
        Chip { objectName: "micChip"; visible: Hud.micLive; text: qsTr("MIC LIVE"); tone: "danger" }
        Chip { objectName: "camChip"; visible: Hud.camLive; text: qsTr("CAM LIVE"); tone: "danger" }
        Chip {
            objectName: "approvalsChip"
            visible: Hud.pendingApprovals > 0
            text: qsTr("APPROVALS %1").arg(Hud.pendingApprovals)
            tone: "warning"
            onClicked: Hud.showApprovals()
        }
    }

    Row {
        anchors { right: parent.right; rightMargin: Theme.size.spacing * 1.5; verticalCenter: parent.verticalCenter }
        spacing: Theme.size.spacing * 0.5

        Chip {
            objectName: "serviceChip"
            text: Hud.serviceLabel
            tone: Hud.serviceTone
            onClicked: if (Hud.serviceDetail) Hud.say(Hud.serviceDetail)
        }
        Chip {
            text: Hud.alwaysOnTop ? qsTr("PINNED") : qsTr("PIN")
            tone: Hud.alwaysOnTop ? "accent" : "dim"
            onClicked: Hud.command("toggle_pin")
        }
        Chip { text: "–"; onClicked: Hud.collapse() }
        Chip { text: "×"; onClicked: Hud.command("quit") }
    }
}
