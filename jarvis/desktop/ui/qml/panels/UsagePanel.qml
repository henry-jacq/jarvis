import QtQuick
import Jarvis
import ".."

// LLM calls and spend: today, this month, the optional monthly cap, and the
// split by provider and model. Loaded when the panel opens; refreshed as calls
// are recorded.
PanelPage {
    id: page

    readonly property var usage: Hud.usage
    readonly property var providers: usage.providers || []

    function inr(value) { return "₹" + Number(value || 0).toFixed(2) }

    title: qsTr("Usage")
    subtitle: Hud.live ? qsTr("LLM calls and estimated spend, in rupees") : qsTr("Demo data · no real calls")
    count: providers.length

    component Stat: HudCard {
        id: stat
        property string label
        property string value
        width: (totals.width - 3 * totals.spacing) / 4
        height: 70

        HudText {
            anchors { left: parent.left; top: parent.top; margins: 12 }
            text: stat.label
            color: Theme.color.text_dim
            font.pixelSize: Theme.font.size - 2
            font.letterSpacing: 1
        }
        HudText {
            anchors { left: parent.left; bottom: parent.bottom; margins: 12 }
            text: stat.value
            font.family: Theme.font.mono
            font.pixelSize: Theme.font.size + 6
        }
    }

    Row {
        id: totals
        anchors { left: parent.left; right: parent.right; top: parent.top }
        spacing: Theme.size.spacing * 0.7

        Stat { objectName: "usage_todayInr"; label: qsTr("Today"); value: page.inr(page.usage.todayInr) }
        Stat { objectName: "usage_monthInr"; label: qsTr("This month"); value: page.inr(page.usage.monthInr) }
        Stat { objectName: "usage_todayCalls"; label: qsTr("Calls today"); value: String(page.usage.todayCalls || 0) }
        Stat { objectName: "usage_monthCalls"; label: qsTr("Calls this month"); value: String(page.usage.monthCalls || 0) }
    }

    HudCard {
        id: capCard
        anchors { left: parent.left; right: parent.right; top: totals.bottom; topMargin: Theme.size.spacing * 0.7 }
        height: page.usage.capReached ? 86 : 64

        HudText {
            id: capLabel
            objectName: "capLabel"
            anchors { left: parent.left; top: parent.top; leftMargin: 14; topMargin: 12 }
            text: page.usage.hasCap
                ? qsTr("Monthly cap: %1 of %2").arg(page.inr(page.usage.monthInr)).arg(page.inr(page.usage.capInr))
                : qsTr("No monthly cap")
            color: page.usage.hasCap ? Theme.color.text : Theme.color.text_dim
        }

        Rectangle {
            objectName: "capBar"
            visible: page.usage.hasCap
            anchors { left: parent.left; right: parent.right; top: capLabel.bottom; leftMargin: 14; rightMargin: 14; topMargin: 10 }
            height: 6
            radius: 3
            color: Qt.alpha(Theme.color.accent_soft, 0.6)

            Rectangle {
                width: parent.width * (page.usage.capFraction || 0)
                height: parent.height
                radius: parent.radius
                color: page.usage.capReached ? Theme.color.danger
                    : (page.usage.capFraction >= 0.8 ? Theme.color.warning : Theme.color.accent_glow)
                Behavior on width { NumberAnimation { duration: Theme.motion.normal } }
            }
        }

        HudText {
            objectName: "capWarning"
            visible: page.usage.capReached === true
            anchors { left: parent.left; right: parent.right; bottom: parent.bottom; leftMargin: 14; rightMargin: 14; bottomMargin: 10 }
            text: qsTr("Cap reached: calls use the fallback model until next month.")
            color: Theme.color.warning
            font.pixelSize: Theme.font.size - 1
        }
    }

    HudCard {
        anchors { left: parent.left; right: parent.right; top: capCard.bottom; bottom: parent.bottom; topMargin: Theme.size.spacing * 0.7 }

        Row {
            id: columns
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
            readonly property real cell: (width - name.width) / 4

            HudText { id: name; width: parent.width * 0.4; text: qsTr("PROVIDER · MODEL"); color: Theme.color.text_dim; font.pixelSize: Theme.font.size - 2; font.letterSpacing: 1.5 }
            HudText { width: columns.cell; text: qsTr("CALLS"); color: Theme.color.text_dim; font.pixelSize: Theme.font.size - 2; font.letterSpacing: 1.5; horizontalAlignment: Text.AlignRight }
            HudText { width: columns.cell; text: qsTr("TOKENS"); color: Theme.color.text_dim; font.pixelSize: Theme.font.size - 2; font.letterSpacing: 1.5; horizontalAlignment: Text.AlignRight }
            HudText { width: columns.cell; text: qsTr("COST"); color: Theme.color.text_dim; font.pixelSize: Theme.font.size - 2; font.letterSpacing: 1.5; horizontalAlignment: Text.AlignRight }
            HudText { width: columns.cell; text: qsTr("FALLBACKS"); color: Theme.color.text_dim; font.pixelSize: Theme.font.size - 2; font.letterSpacing: 1.5; horizontalAlignment: Text.AlignRight }
        }

        ListView {
            id: list
            objectName: "providerList"
            anchors { left: parent.left; right: parent.right; top: columns.bottom; bottom: parent.bottom; margins: 14 }
            clip: true
            spacing: 6
            model: page.providers
            currentIndex: page.currentIndex

            delegate: Row {
                id: entry
                required property int index
                required property var modelData
                width: ListView.view.width
                height: 28

                HudText {
                    width: name.width
                    anchors.verticalCenter: parent.verticalCenter
                    text: entry.modelData.provider + " · " + entry.modelData.model
                    color: page.currentIndex === entry.index ? Theme.color.accent_glow : Theme.color.text
                }
                HudText { width: columns.cell; anchors.verticalCenter: parent.verticalCenter; horizontalAlignment: Text.AlignRight; font.family: Theme.font.mono; text: String(entry.modelData.calls) }
                HudText { width: columns.cell; anchors.verticalCenter: parent.verticalCenter; horizontalAlignment: Text.AlignRight; font.family: Theme.font.mono; text: String(entry.modelData.tokens) }
                HudText { width: columns.cell; anchors.verticalCenter: parent.verticalCenter; horizontalAlignment: Text.AlignRight; font.family: Theme.font.mono; text: page.inr(entry.modelData.costInr) }
                HudText {
                    width: columns.cell
                    anchors.verticalCenter: parent.verticalCenter
                    horizontalAlignment: Text.AlignRight
                    font.family: Theme.font.mono
                    text: String(entry.modelData.fallbacks)
                    color: entry.modelData.fallbacks > 0 ? Theme.color.text_dim : Theme.color.text
                }
            }
        }

        HudText {
            objectName: "usageEmpty"
            visible: list.count === 0
            anchors.centerIn: parent
            text: page.usage.loaded ? qsTr("No calls yet.") : (Hud.live ? qsTr("Loading…") : qsTr("No calls yet. Ask something to see demo usage."))
            color: Theme.color.text_dim
        }
    }
}
