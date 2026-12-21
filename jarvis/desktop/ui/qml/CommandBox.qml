import QtQuick
import Jarvis

// The command box (Ctrl+Space, or just start typing with the panel open): a
// question line with the last few exchanges above it. Enter sends, Esc closes.
// Replies stream in with a typing cursor; a reply from the fallback model gets
// a small muted tag (not an error), and a failed reply shows its error.
Item {
    id: box

    readonly property bool open: Hud.commandBoxOpen
    // A reply that arrives while the box is closed stays up for a moment.
    property bool lingering: false
    readonly property bool shown: open || (Hud.showReplies && (lingering || Hud.replyActive))

    visible: opacity > 0
    opacity: shown ? 1 : 0
    Behavior on opacity { NumberAnimation { duration: Theme.motion.fast } }

    Connections {
        target: Hud
        function onCommandBoxOpened(seed) {
            input.text = seed
            input.cursorPosition = seed.length
            input.forceActiveFocus()
        }
        function onRepliesChanged() {
            replies.positionViewAtEnd()
            if (!Hud.commandBoxOpen && Hud.lastReply !== "") {
                box.lingering = true
                linger.restart()
            }
        }
    }

    Timer {
        id: linger
        interval: 6000
        onTriggered: box.lingering = false
    }

    Timer {
        id: blink
        property bool on: true
        interval: 500
        repeat: true
        running: box.visible && Hud.replyActive
        onTriggered: on = !on
    }

    // Dim the panel underneath while the box is open; clicks outside close it.
    Rectangle {
        anchors.fill: parent
        radius: Theme.radius.panel
        color: Qt.alpha(Theme.color.background, box.open ? 0.6 : 0.0)
        TapHandler { enabled: box.open; onTapped: Hud.closeCommandBox() }
    }

    HudCard {
        id: replyLog
        objectName: "replyLog"
        visible: Hud.showReplies && Hud.exchangeCount > 0
        anchors {
            left: parent.left; right: parent.right; bottom: field.top
            leftMargin: Theme.size.spacing * 2; rightMargin: Theme.size.spacing * 2; bottomMargin: Theme.size.spacing * 0.5
        }
        height: Math.min(lines.implicitHeight + Theme.size.spacing * 2,
                         parent.height - field.height - Theme.size.spacing * 3)

        Flickable {
            id: replies
            anchors { fill: parent; margins: Theme.size.spacing }
            clip: true
            contentWidth: width
            contentHeight: lines.implicitHeight
            boundsBehavior: Flickable.StopAtBounds

            function positionViewAtEnd() { contentY = Math.max(0, contentHeight - height) }
            onContentHeightChanged: positionViewAtEnd()

            Column {
                id: lines
                width: replies.width
                spacing: Theme.size.spacing * 0.8

                Repeater {
                    model: Hud.exchangeModel

                    delegate: Column {
                        id: exchange
                        required property string prompt
                        required property string text
                        required property bool done
                        required property bool fallback
                        required property string error
                        required property string outcome
                        width: lines.width
                        spacing: 4

                        HudText {
                            width: parent.width
                            text: "› " + exchange.prompt
                            color: Theme.color.text_dim
                            wrapMode: Text.Wrap
                            elide: Text.ElideNone
                        }
                        HudText {
                            objectName: "replyText"
                            width: parent.width
                            visible: text !== ""
                            text: exchange.text + (exchange.done ? "" : (blink.on ? "▍" : " "))
                            wrapMode: Text.Wrap
                            elide: Text.ElideNone
                            font.pixelSize: Theme.font.size + 1
                        }
                        Row {
                            spacing: 8
                            visible: exchange.fallback || exchange.outcome !== ""
                            Chip {
                                objectName: "fallbackTag"
                                visible: exchange.fallback
                                text: qsTr("FALLBACK")
                                tone: "dim"
                            }
                            HudText {
                                visible: exchange.outcome !== ""
                                anchors.verticalCenter: parent.verticalCenter
                                text: exchange.outcome
                                color: Theme.color.text_dim
                                font.pixelSize: Theme.font.size - 1
                            }
                        }
                        HudText {
                            objectName: "replyError"
                            width: parent.width
                            visible: exchange.error !== ""
                            text: exchange.error
                            color: Theme.color.danger
                            wrapMode: Text.Wrap
                            elide: Text.ElideNone
                            font.pixelSize: Theme.font.size - 1
                        }
                    }
                }
            }
        }
    }

    HudCard {
        id: field
        objectName: "commandField"
        visible: box.open
        highlighted: true
        anchors {
            left: parent.left; right: parent.right; bottom: parent.bottom
            leftMargin: Theme.size.spacing * 2; rightMargin: Theme.size.spacing * 2; bottomMargin: Theme.size.spacing
        }
        height: 52

        HudText {
            id: prompt
            anchors { left: parent.left; leftMargin: 16; verticalCenter: parent.verticalCenter }
            text: "›"
            color: Theme.color.accent_glow
            font.pixelSize: Theme.font.size + 6
        }

        TextInput {
            id: input
            objectName: "commandInput"
            anchors {
                left: prompt.right; leftMargin: 10; right: status.left; rightMargin: 12
                verticalCenter: parent.verticalCenter
            }
            enabled: box.open
            clip: true
            color: Theme.color.text
            selectionColor: Theme.color.accent_soft
            selectedTextColor: Theme.color.text
            font.family: Theme.font.family
            font.pixelSize: Theme.font.size + 2
            maximumLength: 4000
            Keys.onReturnPressed: if (Hud.submit(text)) text = ""
            Keys.onEnterPressed: if (Hud.submit(text)) text = ""
            Keys.onEscapePressed: Hud.closeCommandBox()

            HudText {
                anchors { left: parent.left; verticalCenter: parent.verticalCenter }
                visible: input.text === ""
                text: qsTr("Ask Jarvis…")
                color: Theme.color.text_dim
                font.pixelSize: Theme.font.size + 2
            }
        }

        HudText {
            id: status
            objectName: "commandStatus"
            anchors { right: newChat.left; rightMargin: 10; verticalCenter: parent.verticalCenter }
            width: Math.min(implicitWidth, field.width * 0.4)
            text: Hud.commandError !== "" ? Hud.commandError
                : (Hud.live && Hud.serviceState !== "connected" ? qsTr("Service %1").arg(Hud.serviceLabel.toLowerCase()) : "")
            color: Theme.color.warning
            font.pixelSize: Theme.font.size - 1
        }

        Chip {
            id: newChat
            objectName: "newConversation"
            anchors { right: parent.right; rightMargin: 12; verticalCenter: parent.verticalCenter }
            text: qsTr("NEW")
            onClicked: Hud.newConversation()
        }
    }
}
