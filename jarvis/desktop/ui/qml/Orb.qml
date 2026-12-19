import QtQuick
import Jarvis

// The holographic orb: tap to open (or to listen when open), drag to move.
Item {
    id: root

    property real time: 0
    property real level: 0
    property bool listening: false
    // The ring turns red while the real microphone or the gesture camera is live (privacy indicator).
    property bool live: false

    signal tapped()
    signal dragStarted()

    property real listenAmount: listening ? 1 : 0
    Behavior on listenAmount { NumberAnimation { duration: Theme.motion.slow; easing.type: Easing.InOutQuad } }
    Behavior on level { NumberAnimation { duration: 50 } }

    ShaderEffect {
        anchors.fill: parent
        property real time: root.time
        property real level: root.level
        property real listen: root.listenAmount
        property color coreColor: Theme.color.orb_core
        property color glowColor: Theme.color.accent_glow
        property color ringColor: root.live ? Theme.color.danger : Theme.color.accent
        fragmentShader: Qt.resolvedUrl("../shaders/orb.frag.qsb")
    }

    TapHandler { onTapped: root.tapped() }
    DragHandler {
        target: null
        onActiveChanged: if (active) root.dragStarted()
    }
    HoverHandler { cursorShape: Qt.PointingHandCursor }
}
