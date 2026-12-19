import QtQuick
import Jarvis
import ".."

PanelPage {
    id: page

    property int openIndex: -1

    title: qsTr("Jobs")
    subtitle: Hud.live ? qsTr("From the engine · newest first") : qsTr("Demo data · press J for a mock job")
    count: list.count
    onActivated: (i) => {
        if (i < 0) {
            if (!Hud.live)
                Hud.command("mock_job")
        } else {
            openIndex = openIndex === i ? -1 : i
        }
    }

    ListView {
        id: list
        anchors.fill: parent
        clip: true
        spacing: Theme.size.spacing * 0.6
        model: Hud.jobModel
        currentIndex: page.currentIndex
        onCurrentIndexChanged: positionViewAtIndex(currentIndex, ListView.Contain)

        delegate: HudCard {
            id: card
            required property int index
            required property string jobId
            required property string title
            required property string jobState
            required property real progress
            required property string detail
            required property string when
            readonly property bool active: jobState === "running" || jobState === "queued"

            width: ListView.view.width
            height: page.openIndex === index ? 92 : 62
            clip: true
            highlighted: page.currentIndex === index
            Behavior on height { NumberAnimation { duration: Theme.motion.fast } }

            HudText {
                id: jobTitle
                anchors { left: parent.left; top: parent.top; leftMargin: 16; topMargin: 11; right: chip.left; rightMargin: 12 }
                text: card.title
                font.pixelSize: Theme.font.size + 1
            }
            HudText {
                anchors { left: jobTitle.left; top: jobTitle.bottom; topMargin: 3; right: chip.left; rightMargin: 12 }
                text: card.detail + (card.when ? qsTr(" · next %1").arg(card.when) : "")
                color: Theme.color.text_dim
                font.pixelSize: Theme.font.size - 1
            }
            HudText {
                visible: page.openIndex === card.index
                anchors { left: jobTitle.left; bottom: parent.bottom; bottomMargin: 12 }
                text: qsTr("id %1 · state %2 · %3% done").arg(card.jobId).arg(card.jobState).arg(Math.round(card.progress * 100))
                color: Theme.color.text_dim
                font.family: Theme.font.mono
                font.pixelSize: Theme.font.size - 2
            }
            Chip {
                id: chip
                anchors { right: parent.right; rightMargin: 14; top: parent.top; topMargin: 12 }
                text: card.jobState.toUpperCase()
                tone: card.jobState
            }
            Rectangle {
                visible: card.active
                anchors { left: parent.left; right: parent.right; top: parent.top; leftMargin: 16; rightMargin: 16; topMargin: 56 }
                height: 3
                radius: 1.5
                color: Qt.alpha(Theme.color.accent_soft, 0.6)

                Rectangle {
                    width: parent.width * card.progress
                    height: parent.height
                    radius: parent.radius
                    color: Theme.color.accent_glow
                    Behavior on width { NumberAnimation { duration: Theme.motion.normal } }
                }
            }
            TapHandler {
                onTapped: {
                    page.currentIndex = card.index
                    page.activate()
                }
            }
        }
    }

    HudText {
        visible: list.count === 0
        anchors.centerIn: parent
        text: Hud.live ? qsTr("No jobs yet.") : qsTr("No jobs yet. Press J to run a mock job.")
        color: Theme.color.text_dim
    }
}
