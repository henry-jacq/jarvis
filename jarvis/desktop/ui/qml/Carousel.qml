import QtQuick
import Jarvis
import "panels"

// The panels side by side; switching slides the strip.
Item {
    id: root
    clip: true

    readonly property var pages: [home, jobs, connectors, settings, usage]
    readonly property var current: pages[Hud.panelIndex]

    // A gap between pages keeps the neighbours' edges out of the clip.
    readonly property real gap: 64

    Row {
        x: -Hud.panelIndex * (root.width + root.gap)
        spacing: root.gap
        Behavior on x { NumberAnimation { duration: Theme.motion.slow; easing.type: Easing.OutCubic } }

        HomePanel { id: home; width: root.width; height: root.height }
        JobsPanel { id: jobs; width: root.width; height: root.height }
        ConnectorsPanel { id: connectors; width: root.width; height: root.height }
        SettingsPanel { id: settings; width: root.width; height: root.height }
        UsagePanel { id: usage; width: root.width; height: root.height }
    }
}
