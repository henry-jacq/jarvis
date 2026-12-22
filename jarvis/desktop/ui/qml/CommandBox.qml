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
    // The height in use at the bottom, so the result card can sit above it.
    readonly property real occupied: {
        if (!shown)
            return 0
        if (replyLog.visible)
            return height - replyLog.y
        return open ? height - field.y : 0
    }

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
        MouseArea { anchors.fill: parent; enabled: box.open; onClicked: Hud.closeCommandBox() }
    }

    HudCard {
        id: replyLog
        objectName: "replyLog"
        floating: true
        visible: Hud.showReplies && Hud.exchangeCount > 0
        anchors {
            left: parent.left; right: parent.right; bottom: field.top
            leftMargin: Theme.size.spacing * 2; rightMargin: Theme.size.spacing * 2; bottomMargin: Theme.size.spacing * 0.5
        }
        // A result card leaves room for the latest reply only.
        height: Math.min(lines.implicitHeight + Theme.size.spacing * 2,
                         Hud.resultVisible ? 92 : parent.height - field.height - Theme.size.spacing * 3)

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
                        HudText {
                            objectName: "replyOutcome"
                            width: parent.width
                            visible: exchange.outcome !== ""
                            text: exchange.outcome
                            color: Theme.color.text_dim
                            wrapMode: Text.Wrap
                            elide: Text.ElideNone
                            font.pixelSize: Theme.font.size - 1
                        }
                        Chip {
                            objectName: "fallbackTag"
                            visible: exchange.fallback
                            text: qsTr("FALLBACK")
                            tone: "dim"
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
        floating: true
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
            Keys.onReturnPressed: (event) => send(event)
            Keys.onEnterPressed: (event) => send(event)
            Keys.onEscapePressed: Hud.closeCommandBox()
            // The result card above keeps its keys while the line is empty.
            Keys.onUpPressed: (event) => { event.accepted = Hud.resultVisible && Hud.key(event.key, event.modifiers, event.isAutoRepeat) }
            Keys.onDownPressed: (event) => { event.accepted = Hud.resultVisible && Hud.key(event.key, event.modifiers, event.isAutoRepeat) }

            function send(event) {
                if (text.trim() === "" && Hud.resultVisible)
                    Hud.key(event.key, event.modifiers, event.isAutoRepeat)
                else if (Hud.submit(text))
                    text = ""
            }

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
