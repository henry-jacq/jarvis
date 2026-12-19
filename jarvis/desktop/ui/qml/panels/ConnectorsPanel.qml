import QtQuick
import Jarvis
import ".."

PanelPage {
    id: page

    title: qsTr("Connectors")
    subtitle: Hud.live
              ? qsTr("Connectors arrive in Phase 4")
              : qsTr("Demo data · %1 of %2 connected").arg(Hud.connectedConnectors).arg(Hud.totalConnectors)
    count: grid.count
    onActivated: (i) => {
        const item = grid.itemAtIndex(i)
        if (!item)
            return
        if (item.connectorId === "mock")
            Hud.command("mock_connector")
        else
            Hud.say(qsTr("%1 arrives in Phase 4.").arg(item.name))
    }

    GridView {
        id: grid
        anchors.fill: parent
        clip: true
        cellWidth: Math.floor(width / 4)
        cellHeight: 132
        model: Hud.connectorModel
        currentIndex: page.currentIndex
        onCurrentIndexChanged: positionViewAtIndex(currentIndex, GridView.Contain)

        delegate: Item {
            id: cell
            required property int index
            required property string connectorId
            required property string name
            required property string tier
            required property string connState
            required property string detail

            width: grid.cellWidth
            height: grid.cellHeight

            HudCard {
                anchors { fill: parent; margins: 6 }
                highlighted: page.currentIndex === cell.index

                HudText {
                    id: connName
                    anchors { left: parent.left; top: parent.top; margins: 14; right: tierChip.left }
                    text: cell.name
                    font.pixelSize: Theme.font.size + 3
                }
                Chip {
                    id: tierChip
                    anchors { right: parent.right; top: parent.top; margins: 12 }
                    text: cell.tier === "deeplink" ? qsTr("HAND-OFF") : cell.tier.toUpperCase()
                }
                Row {
                    id: stateRow
                    anchors { left: connName.left; top: connName.bottom; topMargin: 10 }
                    spacing: 8
                    StatusDot { tone: cell.connState; anchors.verticalCenter: parent.verticalCenter }
                    HudText { text: cell.connState; font.pixelSize: Theme.font.size - 1 }
                }
                HudText {
                    anchors { left: connName.left; right: parent.right; rightMargin: 14; top: stateRow.bottom; topMargin: 8 }
                    text: cell.detail
                    color: Theme.color.text_dim
                    font.pixelSize: Theme.font.size - 2
                    wrapMode: Text.WordWrap
                    maximumLineCount: 2
                }
                TapHandler {
                    onTapped: {
                        page.currentIndex = cell.index
                        page.activate()
                    }
                }
            }
        }
    }

    HudText {
        visible: grid.count === 0
        anchors.centerIn: parent
        text: qsTr("No connectors yet.")
        color: Theme.color.text_dim
    }
}
