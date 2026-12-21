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
        { label: qsTr("Speak replies"), value: Hud.speakReplies ? qsTr("On, while voice is on") : qsTr("Off"), key: "", command: "", action: "speech" }
    ]

    count: rows.length
    onActivated: (i) => {
        if (i < 0)
            return
        if (rows[i].command)
            Hud.command(rows[i].command)
        else if (rows[i].action === "speech")
            Hud.toggleSpeech()
        else
            Hud.toggleReplies()
    }

    Column {
        id: settingsColumn
        anchors { left: parent.left; top: parent.top }
        width: parent.width * 0.52
        spacing: Theme.size.spacing * 0.5

        Repeater {
            model: page.rows

            HudCard {
                id: row
                required property int index
                required property var modelData
                width: settingsColumn.width
                height: 48
                highlighted: page.currentIndex === index

                HudText {
                    anchors { left: parent.left; leftMargin: 16; verticalCenter: parent.verticalCenter }
                    text: row.modelData.label
                }
                HudText {
                    anchors { right: keyChip.left; rightMargin: 12; verticalCenter: parent.verticalCenter }
                    text: row.modelData.value
                    color: Theme.color.accent_glow
                }
                Chip {
                    id: keyChip
                    visible: text !== ""
                    anchors { right: parent.right; rightMargin: 12; verticalCenter: parent.verticalCenter }
                    text: row.modelData.key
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

    HudCard {
        anchors { left: settingsColumn.right; leftMargin: Theme.size.spacing * 1.2; right: parent.right; top: parent.top; bottom: parent.bottom }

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
            rowSpacing: 5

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
