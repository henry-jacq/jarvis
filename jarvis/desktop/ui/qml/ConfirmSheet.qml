import QtQuick
import Jarvis

// The confirmation sheet: one pending approval at a time, over the panel.
// Approve and Reject are buttons; Enter decides the focused one, arrows/Tab
// switch focus and Esc closes the sheet without deciding (Python handles the
// keys, so gestures and voice will drive it the same way). Spending money,
// sending a message or anything irreversible is marked and focuses Reject.
Item {
    id: sheet

    readonly property var approval: Hud.approval
    readonly property bool onScreen: approval.onScreen === true

    visible: opacity > 0
    opacity: Hud.sheetVisible ? 1 : 0
    Behavior on opacity { NumberAnimation { duration: Theme.motion.fast } }

    // Swallow clicks so the panel underneath stays still while the sheet is up.
    Rectangle {
        anchors.fill: parent
        radius: Theme.radius.panel
        color: Qt.alpha(Theme.color.background, 0.72)
        TapHandler {}
    }

    HudCard {
        id: card
        objectName: "confirmCard"
        anchors.centerIn: parent
        width: Math.min(parent.width - Theme.size.spacing * 4, 560)
        height: column.implicitHeight + Theme.size.spacing * 2.4
        highlighted: true

        Column {
            id: column
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: Theme.size.spacing * 1.2 }
            spacing: Theme.size.spacing * 0.7

            Row {
                spacing: 10
                HudText {
                    text: qsTr("CONFIRM")
                    color: Theme.color.text_dim
                    font.pixelSize: Theme.font.size - 2
                    font.letterSpacing: 2
                    anchors.verticalCenter: parent.verticalCenter
                }
                Chip {
                    objectName: "onScreenChip"
                    visible: sheet.onScreen
                    text: qsTr("ON-SCREEN ONLY")
                    tone: "warning"
                }
                Chip {
                    visible: Hud.pendingApprovals > 1
                    text: qsTr("%1 WAITING").arg(Hud.pendingApprovals)
                }
            }

            HudText {
                objectName: "confirmTitle"
                width: parent.width
                text: sheet.approval.label ? qsTr("Run %1?").arg(sheet.approval.label) : ""
                font.pixelSize: Theme.font.size + 6
            }

            HudText {
                width: parent.width
                visible: text.length > 0
                text: sheet.approval.summary || ""
                color: Theme.color.text_dim
                font.family: Theme.font.mono
                font.pixelSize: Theme.font.size - 1
                wrapMode: Text.Wrap
                maximumLineCount: 3
            }

            HudText {
                width: parent.width
                visible: sheet.onScreen
                text: qsTr("This spends money, sends a message or can't be undone. Only this screen can approve it.")
                color: Theme.color.warning
                font.pixelSize: Theme.font.size - 1
                wrapMode: Text.Wrap
            }

            Row {
                spacing: Theme.size.spacing * 0.6
                anchors.right: parent.right

                SheetButton {
                    objectName: "rejectButton"
                    text: qsTr("Reject")
                    tone: "danger"
                    focused: Hud.sheetFocus === "reject"
                    enabled: !Hud.sheetBusy
                    onClicked: Hud.reject()
                }
                SheetButton {
                    objectName: "approveButton"
                    text: Hud.sheetBusy ? qsTr("Sending…") : qsTr("Approve")
                    tone: "success"
                    focused: Hud.sheetFocus === "approve"
                    enabled: !Hud.sheetBusy
                    onClicked: Hud.approve()
                }
            }

            HudText {
                width: parent.width
                horizontalAlignment: Text.AlignRight
                text: qsTr("Enter decides · ←/→ switch · Esc later")
                color: Theme.color.text_dim
                font.pixelSize: Theme.font.size - 3
            }
        }
    }
}
