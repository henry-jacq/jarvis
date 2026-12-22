import QtQuick
import Jarvis
import ".."

PanelPage {
    id: page

    title: qsTr("Settings")
    subtitle: qsTr("Saved automatically")

    readonly property var rows: [
        { label: qsTr("Always on top"), value: Hud.alwaysOnTop ? qsTr("On") : qsTr("Off"), key: "P", command: "toggle_pin" },
        { label: qsTr("Frame-rate meter"), value: Hud.showFps ? qsTr("On") : qsTr("Off"), key: "F3", command: "toggle_fps" },
        { label: qsTr("Waveform source"), value: Hud.audioSource === "mic" ? qsTr("Microphone, level only") : qsTr("Synthetic"), key: "M", command: "toggle_mic" },
        { label: qsTr("Gesture camera"), value: Hud.camLive ? qsTr("Live") : (Hud.gesturesEnabled ? qsTr("Starting") : qsTr("Off")), key: "G", command: "toggle_camera" },
        { label: qsTr("Panel"), value: Hud.opaque ? qsTr("Opaque") : qsTr("Glass"), key: "O", command: "toggle_opaque" },
        { label: qsTr("Theme"), value: Theme.name, key: "T", command: "cycle_theme" },
        { label: qsTr("Voice"), value: Hud.voiceLabel, key: "V", command: "toggle_voice" },
        { label: qsTr("Show replies"), value: Hud.showReplies ? qsTr("On") : qsTr("Off"), key: "", command: "", action: "replies" },
        { label: qsTr("Speak replies"), value: Hud.speakReplies ? qsTr("On, while voice is on") : qsTr("Off"), key: "", command: "", action: "speech" },
        { label: qsTr("Send memories to Gemini"), value: Hud.memoriesLabel, key: "", command: "", action: "memories",
          enabled: Hud.memoriesReady, note: qsTr("On the free tier, Google may use what's sent to improve its products.") }
    ]

    count: rows.length
    onActivated: (i) => {
        if (i < 0)
            return
        if (rows[i].command)
            Hud.command(rows[i].command)
        else if (rows[i].action === "speech")
            Hud.toggleSpeech()
        else if (rows[i].action === "memories")
            Hud.toggleMemories()
        else
            Hud.toggleReplies()
    }

    Flickable {
        id: settingsArea
        anchors { left: parent.left; top: parent.top; bottom: parent.bottom }
        width: parent.width * 0.52
        clip: true
        contentWidth: width
        contentHeight: settingsColumn.implicitHeight
        boundsBehavior: Flickable.StopAtBounds

        // Keeps the highlighted row in view as Up and Down move it.
        function follow() {
            const item = rowItems.itemAt(page.currentIndex)
            if (!item)
                return
            if (item.y < contentY)
                contentY = item.y
            else if (item.y + item.height > contentY + height)
                contentY = item.y + item.height - height
        }
        Connections {
            target: page
            function onCurrentIndexChanged() { settingsArea.follow() }
        }

        Column {
            id: settingsColumn
            width: Math.floor(settingsArea.width) - 1
            spacing: 5

            Repeater {
                id: rowItems
                model: page.rows

                HudCard {
                    id: row
                    required property int index
                    required property var modelData
                    readonly property bool usable: modelData.enabled !== false
                    objectName: "setting_" + (modelData.action || modelData.command)
                    width: settingsColumn.width
                    height: 38 + (note.visible ? note.implicitHeight + 6 : 0)
                    highlighted: page.currentIndex === index

                    Item {
                        id: line
                        anchors { left: parent.left; right: parent.right; top: parent.top }
                        height: 38
                        opacity: row.usable ? 1 : 0.55

                        HudText {
                            anchors { left: parent.left; leftMargin: 16; verticalCenter: parent.verticalCenter }
                            text: row.modelData.label
                        }
                        HudText {
                            objectName: "settingValue"
                            anchors { right: keyChip.left; rightMargin: 12; verticalCenter: parent.verticalCenter }
                            text: row.modelData.value
                            color: row.usable ? Theme.color.accent_glow : Theme.color.text_dim
                        }
                        Chip {
                            id: keyChip
                            visible: text !== ""
                            anchors { right: parent.right; rightMargin: 12; verticalCenter: parent.verticalCenter }
                            text: row.modelData.key
                        }
                    }
                    HudText {
                        id: note
                        objectName: "settingNote"
                        visible: text !== ""
                        anchors { left: parent.left; leftMargin: 16; right: parent.right; rightMargin: 16; top: line.bottom; topMargin: -4 }
                        text: row.modelData.note || ""
                        color: Theme.color.text_dim
                        font.pixelSize: Theme.font.size - 2
                        wrapMode: Text.Wrap
                        elide: Text.ElideNone
                    }
                    TapHandler {
                        onTapped: {
                            page.currentIndex = row.index
                            page.activate()
                        }
                    }
                }
            }

            HudText {
                visible: Theme.error !== ""
                width: settingsColumn.width
                text: qsTr("Last theme edit not applied: %1").arg(Theme.error)
                color: Theme.color.warning
                font.pixelSize: Theme.font.size - 2
                wrapMode: Text.WordWrap
                elide: Text.ElideNone
            }
        }
    }
    ScrollMark { flick: settingsArea }

    HudCard {
        anchors { left: settingsArea.right; leftMargin: Theme.size.spacing * 1.2; right: parent.right; top: parent.top; bottom: parent.bottom }

        HudText {
            id: keysTitle
            anchors { left: parent.left; top: parent.top; margins: 14 }
            text: qsTr("KEYBOARD")
            color: Theme.color.text_dim
            font.pixelSize: Theme.font.size - 2
            font.letterSpacing: 2
        }

        Grid {
            anchors { left: parent.left; right: parent.right; top: keysTitle.bottom; margins: 14 }
            columns: 2
            columnSpacing: 16
            rowSpacing: 3

            Repeater {
                model: Hud.keyHelp.length * 2   // two cells per entry: keys, then action
                delegate: HudText {
                    required property int index
                    readonly property var entry: Hud.keyHelp[Math.floor(index / 2)]
                    text: index % 2 === 0 ? entry.keys : entry.action
                    color: index % 2 === 0 ? Theme.color.accent_glow : Theme.color.text_dim
                    font.family: index % 2 === 0 ? Theme.font.mono : Theme.font.family
                    font.pixelSize: Theme.font.size - 2
                }
            }
        }
    }
}
