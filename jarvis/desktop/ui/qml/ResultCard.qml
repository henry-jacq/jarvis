import QtQuick
import Jarvis

// What a connector found: rows (events, mail, files) and, for a hand-off, a QR code for the
// phone. It sits above the reply list. Arrows choose, Enter opens a row in full, Esc goes
// back and then closes; Python handles the keys and forgets the result when it closes.
Item {
    id: root

    readonly property var result: Hud.result
    readonly property var rows: result.rows || []
    readonly property bool hasLink: (result.link || "") !== ""
    readonly property var row: rows.length > 0 ? rows[Math.min(Hud.resultIndex, rows.length - 1)] : ({})
    readonly property real pad: Theme.size.spacing * 1.2

    visible: Hud.resultVisible

    // Dims the panel and swallows clicks; a click beside the card closes it.
    Rectangle {
        anchors.fill: parent
        radius: Theme.radius.panel
        color: Qt.alpha(Theme.color.background, 0.86)
        MouseArea {
            anchors.fill: parent
            acceptedButtons: Qt.AllButtons
            hoverEnabled: true
            onClicked: Hud.closeResult()
            onWheel: (wheel) => { wheel.accepted = true }
        }
    }

    HudCard {
        id: card
        objectName: "resultCard"
        floating: true
        highlighted: true
        anchors {
            left: parent.left; right: parent.right; bottom: parent.bottom
            leftMargin: Theme.size.spacing * 2; rightMargin: Theme.size.spacing * 2; bottomMargin: Theme.size.spacing * 0.5
        }
        height: Math.min(parent.height - Theme.size.spacing * 0.5, wanted)

        readonly property real chrome: head.height + foot.height + root.pad * 2 + 20
        readonly property real wanted: {
            if (Hud.resultOpen)
                return chrome + detail.implicitHeight
            const listHeight = root.rows.length > 0 ? list.implicitHeight : 0
            const linkHeight = root.hasLink ? handOff.implicitHeight : 0
            return chrome + Math.max(listHeight, linkHeight)
        }

        MouseArea { anchors.fill: parent; acceptedButtons: Qt.AllButtons }

        Item {
            id: head
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: root.pad }
            height: Math.max(titleColumn.implicitHeight, 24)

            Column {
                id: titleColumn
                anchors { left: parent.left; right: tags.left; rightMargin: 12 }
                spacing: 4
                HudText {
                    objectName: "resultTitle"
                    width: parent.width
                    text: root.result.title || ""
                    color: root.result.ok === false ? Theme.color.danger : Theme.color.text
                    font.pixelSize: Theme.font.size + 6
                }
                HudText {
                    objectName: "resultText"
                    width: parent.width
                    visible: text !== ""
                    text: root.result.text || ""
                    color: Theme.color.text_dim
                    wrapMode: Text.Wrap
                    maximumLineCount: 3
                }
            }
            Row {
                id: tags
                anchors.right: parent.right
                spacing: 8
                Chip {
                    objectName: "privateChip"
                    visible: root.result.private === true
                    text: qsTr("PRIVATE · STAYS ON THIS PC")
                    tone: "success"
                }
                Chip {
                    objectName: "resultClose"
                    text: qsTr("CLOSE")
                    onClicked: Hud.closeResult()
                }
            }
        }

        Item {
            id: body
            anchors {
                left: parent.left; right: parent.right; top: head.bottom; bottom: foot.top
                leftMargin: root.pad; rightMargin: root.pad; topMargin: 12; bottomMargin: 8
            }

            // The rows.
            Flickable {
                id: listArea
                visible: !Hud.resultOpen && root.rows.length > 0
                anchors {
                    left: parent.left; top: parent.top; bottom: parent.bottom
                    right: root.hasLink ? handOff.left : parent.right
                    rightMargin: root.hasLink ? root.pad : 8
                }
                clip: true
                contentWidth: width
                contentHeight: list.implicitHeight
                boundsBehavior: Flickable.StopAtBounds

                function follow() {
                    const item = rowItems.itemAt(Hud.resultIndex)
                    if (!item)
                        return
                    const end = Math.max(0, contentHeight - height)
                    if (item.y < contentY)
                        contentY = item.y
                    else if (item.y + item.height > contentY + height)
                        contentY = Math.min(end, item.y + item.height - height)
                }
                Connections {
                    target: Hud
                    function onResultCursorChanged() { listArea.follow() }
                    function onResultChanged() { listArea.contentY = 0 }
                }

                Column {
                    id: list
                    width: Math.floor(listArea.width) - 1
                    spacing: 6

                    Repeater {
                        id: rowItems
                        model: root.rows

                        delegate: HudCard {
                            id: entry
                            required property int index
                            required property var modelData
                            objectName: "resultRow"
                            width: list.width
                            height: 48
                            highlighted: Hud.resultIndex === index

                            Column {
                                anchors {
                                    left: parent.left; leftMargin: 14; right: when.left; rightMargin: 12
                                    verticalCenter: parent.verticalCenter
                                }
                                spacing: 1
                                HudText { width: parent.width; text: entry.modelData.title }
                                HudText {
                                    width: parent.width
                                    visible: text !== ""
                                    text: entry.modelData.subtitle
                                    color: Theme.color.text_dim
                                    font.pixelSize: Theme.font.size - 2
                                }
                            }
                            HudText {
                                id: when
                                objectName: "resultWhen"
                                anchors { right: parent.right; rightMargin: 14; verticalCenter: parent.verticalCenter }
                                text: entry.modelData.when
                                color: Theme.color.accent_glow
                                font.pixelSize: Theme.font.size - 1
                            }
                            TapHandler { onTapped: Hud.openResultRow(entry.index) }
                        }
                    }
                }
            }
            ScrollMark { flick: listArea; visible: listArea.visible && listArea.contentHeight > listArea.height + 1 }

            // One row in full.
            Flickable {
                id: detailArea
                objectName: "resultDetailArea"
                visible: Hud.resultOpen
                anchors { fill: parent; rightMargin: 8 }
                clip: true
                contentWidth: width
                contentHeight: detail.implicitHeight
                boundsBehavior: Flickable.StopAtBounds
                onVisibleChanged: contentY = 0

                Connections {
                    target: Hud
                    function onResultScroll(steps) {
                        const end = Math.max(0, detailArea.contentHeight - detailArea.height)
                        detailArea.contentY = Math.max(0, Math.min(end, detailArea.contentY + steps * detailArea.height * 0.6))
                    }
                }

                Column {
                    id: detail
                    width: detailArea.width
                    spacing: 8

                    HudText {
                        width: parent.width
                        text: root.row.title || ""
                        font.pixelSize: Theme.font.size + 3
                        wrapMode: Text.Wrap
                        elide: Text.ElideNone
                    }
                    HudText {
                        width: parent.width
                        visible: text !== ""
                        text: [root.row.when, root.row.subtitle].filter((part) => part).join(" · ")
                        color: Theme.color.text_dim
                        wrapMode: Text.Wrap
                        elide: Text.ElideNone
                    }
                    HudText {
                        objectName: "resultDetail"
                        width: parent.width
                        text: Hud.resultOpen ? (root.row.detail || qsTr("Nothing more to show.")) : ""
                        color: root.row.detail ? Theme.color.text : Theme.color.text_dim
                        wrapMode: Text.Wrap
                        elide: Text.ElideNone
                        lineHeight: 1.15
                    }
                }
            }
            ScrollMark { flick: detailArea; visible: detailArea.visible && detailArea.contentHeight > detailArea.height + 1 }

            // The hand-off: a code for the phone, and the same link as text.
            Item {
                id: handOff
                visible: !Hud.resultOpen && root.hasLink
                x: root.rows.length > 0 ? parent.width - width : 0
                width: root.rows.length > 0 ? Math.round(parent.width * 0.42) : parent.width
                height: parent.height
                readonly property bool stacked: root.rows.length > 0
                readonly property bool scannable: !!root.result.qr && root.result.qr.size > 0
                implicitHeight: {
                    if (!scannable)
                        return linkColumn.implicitHeight
                    return stacked ? 190 + linkColumn.implicitHeight : 240
                }

                QrCode {
                    id: code
                    objectName: "qrCode"
                    code: root.result.qr || ({})
                    side: handOff.stacked ? Math.min(180, parent.width, parent.height - linkColumn.implicitHeight - 8)
                                          : Math.min(240, parent.height)
                }
                Column {
                    id: linkColumn
                    x: handOff.scannable && !handOff.stacked ? code.width + root.pad : 0
                    y: handOff.scannable && handOff.stacked ? code.height + 8 : 0
                    width: parent.width - x
                    spacing: 8

                    HudText {
                        width: parent.width
                        text: handOff.scannable ? qsTr("Scan with your phone's camera, or open this link:") : qsTr("Open this link:")
                        color: Theme.color.text_dim
                        wrapMode: Text.Wrap
                    }
                    HudText {
                        objectName: "resultLink"
                        width: parent.width
                        text: root.result.link || ""
                        color: Theme.color.accent_glow
                        font.family: Theme.font.mono
                        wrapMode: Text.WrapAnywhere
                        maximumLineCount: 8
                    }
                }
            }
        }

        HudText {
            id: foot
            anchors { left: parent.left; right: parent.right; bottom: parent.bottom; margins: root.pad }
            text: {
                if (Hud.resultOpen)
                    return qsTr("↑/↓ scroll · Esc back")
                if (root.rows.length === 0)
                    return qsTr("Esc closes")
                const zone = root.result.timed ? qsTr(" · times in IST") : ""
                return qsTr("↑/↓ choose · Enter opens · Esc closes") + zone
            }
            horizontalAlignment: Text.AlignRight
            color: Theme.color.text_dim
            font.pixelSize: Theme.font.size - 3
        }
    }
}
