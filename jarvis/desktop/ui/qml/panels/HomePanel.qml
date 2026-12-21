import QtQuick
import QtQuick.Effects
import Jarvis
import ".."

PanelPage {
    id: page

    property date now: new Date()

    title: greeting(now)
    subtitle: Qt.formatDate(now, "dddd, d MMMM")

    function greeting(d) {
        const h = d.getHours()
        if (h >= 5 && h < 12) return qsTr("Good morning.")
        if (h >= 12 && h < 17) return qsTr("Good afternoon.")
        return qsTr("Good evening.")
    }

    // Demo mode keeps the mock actions; live mode talks to the engine service.
    readonly property var actions: Hud.live ? [
        { label: qsTr("Review approvals (%1)").arg(Hud.pendingApprovals), key: "", command: "" },
        { label: qsTr("Next theme"), key: "T", command: "cycle_theme" },
        { label: Hud.alwaysOnTop ? qsTr("Unpin from top") : qsTr("Pin on top"), key: "P", command: "toggle_pin" }
    ] : [
        { label: qsTr("Run a mock job"), key: "J", command: "mock_job" },
        { label: qsTr("Show a mock notice"), key: "N", command: "mock_notice" },
        { label: qsTr("Next theme"), key: "T", command: "cycle_theme" },
        { label: Hud.alwaysOnTop ? qsTr("Unpin from top") : qsTr("Pin on top"), key: "P", command: "toggle_pin" }
    ]

    count: actions.length
    onActivated: (i) => {
        if (i < 0)
            return
        if (actions[i].command)
            Hud.command(actions[i].command)
        else
            Hud.showApprovals()
    }

    Timer {
        interval: 1000
        running: true
        repeat: true
        onTriggered: page.now = new Date()
    }

    Item {
        id: left
        anchors { left: parent.left; top: parent.top; bottom: parent.bottom }
        width: parent.width * 0.56

        HudText {
            id: clock
            anchors { left: parent.left; top: parent.top }
            text: Qt.formatTime(page.now, "HH:mm")
            font.family: Theme.font.mono
            font.pixelSize: Theme.font.size * 4.6
            font.weight: Font.Light
            layer.enabled: true
            layer.effect: MultiEffect {
                shadowEnabled: true
                shadowColor: Theme.color.accent_glow
                shadowBlur: 0.8
                shadowOpacity: Theme.glow.intensity
                shadowHorizontalOffset: 0
                shadowVerticalOffset: 0
            }
        }

        Row {
            id: stats
            anchors { left: parent.left; right: parent.right; top: clock.bottom; topMargin: Theme.size.spacing * 0.5 }
            spacing: Theme.size.spacing * 0.7

            Repeater {
                model: [
                    { label: qsTr("Jobs running"), value: String(Hud.runningJobs), tone: Hud.runningJobs > 0 ? "running" : "dim" },
                    { label: qsTr("Approvals"), value: String(Hud.pendingApprovals), tone: Hud.pendingApprovals > 0 ? "warning" : "dim" },
                    { label: qsTr("Connected"), value: Hud.connectedConnectors + " / " + Hud.totalConnectors, tone: Hud.connectedConnectors > 0 ? "success" : "dim" },
                    { label: qsTr("Microphone"), value: Hud.micLive ? qsTr("Live") : qsTr("Off"), tone: Hud.micLive ? "danger" : "dim" }
                ]

                HudCard {
                    id: stat
                    required property var modelData
                    width: (stats.width - 3 * stats.spacing) / 4
                    height: 66

                    HudText {
                        anchors { left: parent.left; top: parent.top; margins: 12 }
                        text: stat.modelData.label
                        color: Theme.color.text_dim
                        font.pixelSize: Theme.font.size - 2
                        font.letterSpacing: 1
                    }
                    Row {
                        anchors { left: parent.left; bottom: parent.bottom; margins: 12 }
                        spacing: 8
                        StatusDot { tone: stat.modelData.tone; anchors.verticalCenter: parent.verticalCenter }
                        HudText { text: stat.modelData.value; font.pixelSize: Theme.font.size + 5 }
                    }
                }
            }
        }

        Column {
            anchors { left: parent.left; right: parent.right; top: stats.bottom; topMargin: Theme.size.spacing }
            spacing: Theme.size.spacing * 0.5

            HudText {
                text: qsTr("QUICK ACTIONS")
                color: Theme.color.text_dim
                font.pixelSize: Theme.font.size - 2
                font.letterSpacing: 2
            }

            Repeater {
                model: page.actions

                HudCard {
                    id: action
                    required property int index
                    required property var modelData
                    width: parent.width
                    height: 40
                    highlighted: page.currentIndex === index

                    HudText {
                        anchors { left: parent.left; leftMargin: 14; verticalCenter: parent.verticalCenter }
                        text: action.modelData.label
                    }
                    Chip {
                        visible: action.modelData.key !== ""
                        anchors { right: parent.right; rightMargin: 10; verticalCenter: parent.verticalCenter }
                        text: action.modelData.key
                    }
                    TapHandler {
                        onTapped: {
                            page.currentIndex = action.index
                            page.activate()
                        }
                    }
                }
            }
        }
    }

    HudCard {
        anchors { left: left.right; leftMargin: Theme.size.spacing * 1.2; right: parent.right; top: parent.top; bottom: parent.bottom }

        HudText {
            id: replyTitle
            anchors { left: parent.left; top: parent.top; margins: 14 }
            text: qsTr("LAST REPLY")
            color: Theme.color.text_dim
            font.pixelSize: Theme.font.size - 2
            font.letterSpacing: 2
        }
        Chip {
            id: askButton
            objectName: "askButton"
            anchors { right: parent.right; rightMargin: 12; verticalCenter: replyTitle.verticalCenter }
            text: qsTr("ASK · CTRL+SPACE")
            tone: "accent"
            onClicked: Hud.openCommandBox("")
        }
        HudText {
            id: lastReply
            objectName: "lastReply"
            anchors { left: parent.left; right: parent.right; top: askButton.bottom; leftMargin: 14; rightMargin: 14; topMargin: 8 }
            text: Hud.lastReply !== "" ? Hud.lastReply : qsTr("Nothing asked yet.")
            color: Hud.lastReply !== "" ? Theme.color.text : Theme.color.text_dim
            font.pixelSize: Theme.font.size - 1
            wrapMode: Text.Wrap
            maximumLineCount: 3
        }

        HudText {
            id: activityTitle
            anchors { left: parent.left; top: lastReply.bottom; leftMargin: 14; topMargin: Theme.size.spacing }
            text: qsTr("ACTIVITY")
            color: Theme.color.text_dim
            font.pixelSize: Theme.font.size - 2
            font.letterSpacing: 2
        }

        ListView {
            anchors { left: parent.left; right: parent.right; top: activityTitle.bottom; bottom: parent.bottom; margins: 14 }
            clip: true
            spacing: 8
            model: Hud.noticeModel

            delegate: Row {
                id: entry
                required property string text
                required property string level
                required property string time
                width: ListView.view.width
                spacing: 8

                StatusDot { tone: entry.level; anchors.verticalCenter: parent.verticalCenter }
                HudText {
                    text: entry.time
                    color: Theme.color.text_dim
                    font.family: Theme.font.mono
                    font.pixelSize: Theme.font.size - 2
                    anchors.verticalCenter: parent.verticalCenter
                }
                HudText {
                    width: entry.width - 70
                    text: entry.text
                    font.pixelSize: Theme.font.size - 1
                    anchors.verticalCenter: parent.verticalCenter
                }
            }
        }
    }
}
