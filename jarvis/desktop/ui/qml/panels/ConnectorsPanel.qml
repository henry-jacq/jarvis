import QtQuick
import Jarvis
import ".."

// The connectors and their state. Enter (or a click) opens one: what it may contact and
// open, its recent activity, Connect or Disconnect, and the actions that need no details.
PanelPage {
    id: page

    readonly property bool detailOpen: Hud.connectorOpen
    readonly property var detail: Hud.connectorDetail
    readonly property bool connected: detail.connState === "connected"
    // What Up and Down step through in the detail view. Disconnect never comes first, so a
    // second Enter can't sign anything out.
    readonly property var steps: {
        if (!detailOpen)
            return []
        const auth = detail.needsSignIn ? [{ kind: "auth" }] : []
        const back = [{ kind: "back" }]
        const run = (detail.actions || []).filter((a) => a.runnable).map((a) => ({ kind: "run", action: a }))
        const log = (detail.activity || []).map((a, i) => ({ kind: "log", index: i }))
        return (connected ? back.concat(auth) : auth.concat(back)).concat(run, log)
    }
    readonly property var target: steps[Math.min(currentIndex, steps.length - 1)] || ({ kind: "" })
    property int gridIndex: 0

    title: detailOpen ? detail.name || "" : qsTr("Connectors")
    subtitle: {
        if (detailOpen)
            return detail.detail || ""
        const demo = Hud.live ? "" : qsTr("Demo data · open one to try its sample · ")
        return demo + qsTr("%1 of %2 connected").arg(Hud.connectedConnectors).arg(Hud.totalConnectors)
    }
    count: detailOpen ? steps.length : Hud.connectorModel.count

    onDetailOpenChanged: {
        if (detailOpen) {
            gridIndex = currentIndex
            currentIndex = 0
        } else {
            currentIndex = Math.min(gridIndex, Math.max(0, Hud.connectorModel.count - 1))
        }
    }
    onActivated: (i) => {
        if (detailOpen)
            run(steps[i])
        else
            Hud.openConnectorAt(i)
    }

    function run(step) {
        if (!step)
            return
        if (step.kind === "back")
            Hud.closeConnector()
        else if (step.kind === "auth")
            Hud.toggleConnection()
        else if (step.kind === "run")
            Hud.runAction(step.action.name)
    }

    GridView {
        id: grid
        objectName: "connectorGrid"
        visible: !page.detailOpen
        anchors.fill: parent
        clip: true
        cellWidth: Math.floor(width / 4)
        cellHeight: 132
        model: Hud.connectorModel
        currentIndex: page.detailOpen ? page.gridIndex : page.currentIndex
        onCurrentIndexChanged: positionViewAtIndex(currentIndex, GridView.Contain)

        delegate: Item {
            id: cell
            required property int index
            required property string connectorId
            required property string name
            required property string tierLabel
            required property string connState
            required property string detail
            required property bool needsSignIn

            width: grid.cellWidth
            height: grid.cellHeight

            HudCard {
                anchors { fill: parent; margins: 6 }
                highlighted: page.currentIndex === cell.index

                HudText {
                    id: connName
                    anchors { left: parent.left; top: parent.top; margins: 14; right: tierChip.left; rightMargin: 6 }
                    text: cell.name
                    font.pixelSize: Theme.font.size + 3
                }
                Chip {
                    id: tierChip
                    objectName: "tierChip"
                    anchors { right: parent.right; top: parent.top; margins: 12 }
                    text: cell.tierLabel
                }
                Row {
                    id: stateRow
                    anchors { left: connName.left; top: connName.bottom; topMargin: 10 }
                    spacing: 8
                    StatusDot { tone: cell.connState; anchors.verticalCenter: parent.verticalCenter }
                    HudText {
                        text: cell.needsSignIn && cell.connState === "disconnected" ? qsTr("sign in to use") : cell.connState
                        font.pixelSize: Theme.font.size - 1
                    }
                }
                HudText {
                    anchors { left: connName.left; right: parent.right; rightMargin: 14; top: stateRow.bottom; topMargin: 8 }
                    text: cell.detail
                    color: Theme.color.text_dim
                    font.pixelSize: Theme.font.size - 2
                    wrapMode: Text.Wrap
                    maximumLineCount: 2
                }
                TapHandler {
                    enabled: !page.detailOpen
                    onTapped: {
                        page.currentIndex = cell.index
                        page.activate()
                    }
                }
            }
        }
    }

    HudText {
        visible: Hud.connectorModel.count === 0 && !page.detailOpen
        anchors.centerIn: parent
        text: Hud.live && Hud.serviceState !== "connected" ? qsTr("No connectors: the engine is offline.")
                                                            : qsTr("No connectors yet.")
        color: Theme.color.text_dim
    }

    // --- one connector -----------------------------------------------------------
    component Heading: HudText {
        color: Theme.color.text_dim
        font.pixelSize: Theme.font.size - 2
        font.letterSpacing: 2
    }

    Item {
        id: view
        objectName: "connectorDetail"
        anchors.fill: parent
        visible: page.detailOpen

        HudCard {
            id: about
            anchors { left: parent.left; top: parent.top; bottom: parent.bottom }
            width: Math.round(parent.width * 0.46)
            clip: true

            Flickable {
                id: aboutScroll
                anchors { fill: parent; margins: 16 }
                clip: true
                contentWidth: width
                contentHeight: aboutColumn.implicitHeight
                boundsBehavior: Flickable.StopAtBounds

                Column {
                    id: aboutColumn
                    width: aboutScroll.width
                    spacing: 12

                    Row {
                        spacing: 10
                        StatusDot { tone: page.detail.connState || "dim"; anchors.verticalCenter: parent.verticalCenter }
                        HudText { text: page.detail.connState || ""; anchors.verticalCenter: parent.verticalCenter }
                        Chip { text: page.detail.tierLabel || "" }
                    }
                    HudText {
                        width: parent.width
                        visible: text !== ""
                        text: page.detail.description || ""
                        wrapMode: Text.Wrap
                        elide: Text.ElideNone
                    }

                    Row {
                        spacing: 10
                        layoutDirection: page.connected ? Qt.LeftToRight : Qt.RightToLeft

                        SheetButton {
                            objectName: "connectorBack"
                            text: qsTr("Back")
                            focused: page.target.kind === "back"
                            onClicked: Hud.closeConnector()
                        }
                        SheetButton {
                            objectName: "connectorAuth"
                            visible: page.detail.needsSignIn === true
                            enabled: page.detail.busy !== true
                            text: {
                                if (page.detail.busy)
                                    return qsTr("Working…")
                                return page.connected ? qsTr("Disconnect") : qsTr("Connect")
                            }
                            tone: page.connected ? "danger" : "success"
                            focused: page.target.kind === "auth"
                            onClicked: Hud.toggleConnection()
                        }
                    }

                    Heading { text: qsTr("MAY CONTACT") }
                    HudText {
                        objectName: "connectorHosts"
                        width: parent.width
                        text: (page.detail.hosts || []).join("\n") || qsTr("Nothing: it works on this PC only.")
                        wrapMode: Text.WrapAnywhere
                        elide: Text.ElideNone
                        font.pixelSize: Theme.font.size - 1
                    }
                    Heading { text: qsTr("MAY OPEN") }
                    HudText {
                        objectName: "connectorOpens"
                        width: parent.width
                        text: (page.detail.opens || []).join("\n") || qsTr("Nothing.")
                        wrapMode: Text.WrapAnywhere
                        elide: Text.ElideNone
                        font.pixelSize: Theme.font.size - 1
                    }
                }
            }
            ScrollMark { flick: aboutScroll }
        }

        HudCard {
            anchors { left: about.right; leftMargin: Theme.size.spacing; right: parent.right; top: parent.top; bottom: parent.bottom }
            clip: true

            Flickable {
                id: logScroll
                anchors { fill: parent; margins: 16 }
                clip: true
                contentWidth: width
                contentHeight: logColumn.implicitHeight
                boundsBehavior: Flickable.StopAtBounds

                // Keeps the highlighted action or activity line in view.
                function follow() {
                    let item = null
                    if (page.target.kind === "run")
                        item = runItems.itemAt(page.steps.filter((s) => s.kind === "run").indexOf(page.target))
                    else if (page.target.kind === "log")
                        item = logItems.itemAt(page.target.index)
                    const end = Math.max(0, contentHeight - height)
                    if (!item)
                        contentY = 0
                    else
                        contentY = Math.max(0, Math.min(end, item.mapToItem(logColumn, 0, 0).y + item.height / 2 - height / 2))
                }
                Connections {
                    target: page
                    function onCurrentIndexChanged() { if (page.detailOpen) logScroll.follow() }
                }

                Column {
                    id: logColumn
                    width: logScroll.width
                    spacing: 8

                    Heading { visible: runItems.count > 0; text: qsTr("ACTIONS") }
                    Repeater {
                        id: runItems
                        model: (page.detail.actions || []).filter((a) => a.runnable)

                        delegate: HudCard {
                            id: act
                            required property var modelData
                            objectName: "connectorAction"
                            width: logColumn.width
                            height: 34
                            highlighted: page.target.kind === "run" && page.target.action.name === modelData.name

                            HudText {
                                anchors { left: parent.left; leftMargin: 12; right: asks.left; rightMargin: 8; verticalCenter: parent.verticalCenter }
                                text: act.modelData.title
                            }
                            HudText {
                                id: asks
                                anchors { right: parent.right; rightMargin: 12; verticalCenter: parent.verticalCenter }
                                text: act.modelData.effect === "none" ? "" : qsTr("asks first")
                                color: Theme.color.warning
                                font.pixelSize: Theme.font.size - 2
                            }
                            TapHandler { onTapped: Hud.runAction(act.modelData.name) }
                        }
                    }

                    Heading { topPadding: runItems.count > 0 ? 8 : 0; text: qsTr("RECENT ACTIVITY") }
                    HudText {
                        objectName: "activityNote"
                        width: parent.width
                        visible: text !== ""
                        text: page.detail.activityNote || ""
                        color: Theme.color.text_dim
                        wrapMode: Text.Wrap
                        elide: Text.ElideNone
                    }
                    Repeater {
                        id: logItems
                        model: page.detail.activity || []

                        delegate: Rectangle {
                            id: line
                            required property int index
                            required property var modelData
                            objectName: "activityLine"
                            width: logColumn.width
                            height: Math.max(22, summary.implicitHeight + 6)
                            radius: Theme.radius.control
                            color: Qt.alpha(Theme.color.accent_soft,
                                            page.target.kind === "log" && page.target.index === index ? 0.4 : 0)

                            StatusDot {
                                id: dot
                                tone: line.modelData.ok ? "success" : "danger"
                                anchors { left: parent.left; leftMargin: 6; verticalCenter: parent.verticalCenter }
                            }
                            HudText {
                                id: at
                                anchors { left: dot.right; leftMargin: 8; verticalCenter: parent.verticalCenter }
                                width: 92
                                text: line.modelData.time
                                color: Theme.color.text_dim
                                font.pixelSize: Theme.font.size - 2
                            }
                            HudText {
                                id: summary
                                anchors { left: at.right; leftMargin: 8; right: parent.right; rightMargin: 6; verticalCenter: parent.verticalCenter }
                                text: line.modelData.summary
                                wrapMode: Text.Wrap
                                maximumLineCount: 2
                                font.pixelSize: Theme.font.size - 1
                            }
                        }
                    }
                }
            }
            ScrollMark { flick: logScroll }
        }
    }
}
