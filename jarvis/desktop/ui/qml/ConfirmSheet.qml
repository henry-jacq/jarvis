import QtQuick
import Jarvis

// The confirmation sheet: one pending approval at a time, over the panel.
// Approve and Reject are buttons; Enter decides the focused one, left/right
// switch focus and Esc closes the sheet without deciding (Python handles the
// keys, so gestures and voice drive it the same way). Spending money, sending
// a message or anything irreversible is marked and focuses Reject.
//
// A connector's request shows everything that will be sent or saved: every
// field in full and the whole body. If that is taller than the sheet it
// scrolls, and Python keeps Approve off until the end has been on screen.
Item {
    id: sheet

    readonly property var approval: Hud.approval
    readonly property string approvalId: approval.approvalId || ""
    readonly property bool onScreen: approval.onScreen === true
    readonly property bool hasPreview: approval.hasPreview === true
    readonly property real pad: Theme.size.spacing * 1.2

    visible: opacity > 0
    opacity: Hud.sheetVisible ? 1 : 0
    Behavior on opacity { NumberAnimation { duration: Theme.motion.fast } }

    // Swallow clicks and wheel turns so the panel underneath stays still while the sheet is up.
    Rectangle {
        anchors.fill: parent
        radius: Theme.radius.panel
        color: Qt.alpha(Theme.color.background, 0.86)
        MouseArea {
            anchors.fill: parent
            acceptedButtons: Qt.AllButtons
            hoverEnabled: true
            onWheel: (wheel) => { wheel.accepted = true }
        }
    }

    HudCard {
        id: card
        objectName: "confirmCard"
        floating: true
        anchors.centerIn: parent
        width: Math.min(parent.width - Theme.size.spacing * 4, sheet.hasPreview ? 680 : 560)
        height: top.implicitHeight + bottom.implicitHeight + sheet.pad * 2.6
                + (sheet.hasPreview ? preview.height + sheet.pad : 0)
        highlighted: true

        Column {
            id: top
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: sheet.pad }
            spacing: Theme.size.spacing * 0.7

            Item {
                width: parent.width
                height: 24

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
                    objectName: "confirmExpiry"
                    anchors { right: parent.right; verticalCenter: parent.verticalCenter }
                    visible: text !== ""
                    text: {
                        if (!sheet.approval.expires)
                            return ""
                        const line = Hud.sheetExpired ? qsTr("Expired at %1") : qsTr("Expires at %1")
                        return line.arg(sheet.approval.expires)
                    }
                    color: Hud.sheetExpired ? Theme.color.danger : Theme.color.text_dim
                    font.pixelSize: Theme.font.size - 1
                }
            }

            HudText {
                objectName: "confirmTitle"
                width: parent.width
                text: {
                    if (sheet.approval.title)
                        return sheet.approval.title
                    return sheet.approval.label ? qsTr("Run %1?").arg(sheet.approval.label) : ""
                }
                font.pixelSize: Theme.font.size + 6
                wrapMode: Text.Wrap
                elide: Text.ElideNone
            }

            HudText {
                objectName: "confirmSummary"
                width: parent.width
                visible: text.length > 0
                text: sheet.approval.summary || ""
                color: Theme.color.text_dim
                font.family: Theme.font.mono
                font.pixelSize: Theme.font.size - 1
                wrapMode: Text.Wrap
                maximumLineCount: 3
            }
        }

        // The preview: fields, then the body, in one scrolling area.
        Rectangle {
            id: preview
            visible: sheet.hasPreview
            anchors { left: parent.left; right: parent.right; top: top.bottom; margins: sheet.pad }
            height: Math.max(48, Math.min(previewColumn.implicitHeight + 24,
                                          sheet.height - top.implicitHeight - bottom.implicitHeight - sheet.pad * 5))
            radius: Theme.radius.control
            color: Qt.alpha(Theme.color.background, 0.55)
            border.width: 1
            border.color: Qt.alpha(Theme.color.panel_border, 0.25)

            Flickable {
                id: scroll
                objectName: "previewScroll"
                anchors { fill: parent; margins: 12; rightMargin: 18 }
                clip: true
                contentWidth: width
                contentHeight: previewColumn.implicitHeight
                boundsBehavior: Flickable.StopAtBounds

                // The request this area has been laid out for. Until it matches, nothing is
                // reported: the previous request's scroll position says nothing about this one.
                property string settled: ""

                // A function, not a binding: handlers can run before bindings catch up.
                function atEnd() { return contentY + height >= contentHeight - 1 }
                function settle() {
                    contentY = 0
                    fieldList.forceLayout()
                    previewColumn.forceLayout()
                    settled = sheet.approvalId
                    report()
                }
                function report() {
                    if (settled !== "" && settled === sheet.approvalId && height > 0)
                        Hud.previewSeen(settled, atEnd())
                }

                onContentYChanged: if (atEnd()) report()
                onContentHeightChanged: report()
                onHeightChanged: report()

                Column {
                    id: previewColumn
                    width: scroll.width
                    spacing: 14

                    Column {
                        id: fieldList
                        width: parent.width
                        spacing: 8

                        Repeater {
                            model: sheet.approval.fields || []

                            delegate: Item {
                                id: field
                                required property var modelData
                                width: fieldList.width
                                height: Math.max(fieldLabel.implicitHeight, fieldValue.implicitHeight)

                                HudText {
                                    id: fieldLabel
                                    objectName: "fieldLabel"
                                    width: 104
                                    text: field.modelData.label
                                    color: Theme.color.text_dim
                                    wrapMode: Text.Wrap
                                    elide: Text.ElideNone
                                }
                                HudText {
                                    id: fieldValue
                                    objectName: "fieldValue"
                                    anchors { left: fieldLabel.right; leftMargin: 12; right: parent.right }
                                    text: field.modelData.value
                                    wrapMode: Text.Wrap
                                    elide: Text.ElideNone
                                }
                            }
                        }
                    }

                    HudText {
                        objectName: "previewBody"
                        width: parent.width
                        visible: text !== ""
                        text: sheet.approval.body || ""
                        wrapMode: Text.Wrap
                        elide: Text.ElideNone
                        lineHeight: 1.15
                    }
                }
            }
            ScrollMark { flick: scroll }
        }

        Column {
            id: bottom
            anchors { left: parent.left; right: parent.right; bottom: parent.bottom; margins: sheet.pad }
            spacing: Theme.size.spacing * 0.7

            HudText {
                width: parent.width
                visible: sheet.onScreen
                text: qsTr("This spends money, sends a message or can't be undone. Only this screen can approve it.")
                color: Theme.color.warning
                font.pixelSize: Theme.font.size - 1
                wrapMode: Text.Wrap
            }

            Item {
                width: parent.width
                height: buttons.height

                HudText {
                    objectName: "approveHint"
                    anchors { left: parent.left; right: buttons.left; rightMargin: 14; verticalCenter: parent.verticalCenter }
                    text: Hud.approveBlocked
                    color: Hud.sheetExpired ? Theme.color.danger : Theme.color.accent_glow
                    wrapMode: Text.Wrap
                    elide: Text.ElideNone
                }
                Row {
                    id: buttons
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
                        enabled: !Hud.sheetBusy && Hud.approveBlocked === ""
                        onClicked: Hud.approve()
                    }
                }
            }

            HudText {
                width: parent.width
                horizontalAlignment: Text.AlignRight
                text: sheet.hasPreview ? qsTr("Enter decides · ←/→ switch · ↑/↓ scroll · Esc later")
                                       : qsTr("Enter decides · ←/→ switch · Esc later")
                color: Theme.color.text_dim
                font.pixelSize: Theme.font.size - 3
            }
        }
    }

    onApprovalIdChanged: {
        scroll.settled = ""
        Qt.callLater(scroll.settle)
    }

    Connections {
        target: Hud
        function onPreviewScroll(steps) {
            const end = Math.max(0, scroll.contentHeight - scroll.height)
            scroll.contentY = Math.max(0, Math.min(end, scroll.contentY + steps * scroll.height * 0.6))
        }
    }
}
