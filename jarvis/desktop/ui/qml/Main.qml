import QtQuick
import QtQuick.Window
import Jarvis

// The HUD window. Collapsed it is just the orb; open it grows into the glass
// panel around the orb. Python (ui/window.py) resizes the window and reads
// orbCenterX/Y so the orb stays still on screen while that happens.
Window {
    id: win

    visible: false
    title: qsTr("Jarvis")
    color: Hud.opaque && win.open ? Theme.color.background : "transparent"
    flags: Qt.Window | Qt.FramelessWindowHint | (Hud.alwaysOnTop ? Qt.WindowStaysOnTopHint : 0)

    // --- layout --------------------------------------------------------------
    readonly property real margin: Theme.glow.margin
    readonly property real zoom: Hud.zoom
    readonly property real spacing: Theme.size.spacing
    readonly property real coreSize: Theme.size.orb * 0.6
    readonly property real headerHeight: Math.max(84, coreSize + spacing)
    readonly property real orbLocalX: spacing + coreSize / 2
    readonly property real orbLocalY: headerHeight / 2
    readonly property real orbCenterX: margin + orbLocalX * zoom
    readonly property real orbCenterY: margin + orbLocalY * zoom

    // Layout mode: lags Hud.expanded until the collapse animation has finished.
    property bool open: false
    // Shared clock for the shaders, in seconds.
    property real clock: 0

    FrameAnimation {
        running: win.visible
        onTriggered: win.clock = (win.clock + frameTime) % 10000
    }

    Connections {
        target: Hud
        function onExpandedChanged() {
            if (Hud.expanded) {
                collapseAnim.stop()
                win.open = true
                expandAnim.restart()
            } else {
                expandAnim.stop()
                collapseAnim.restart()
            }
        }
        function onCommandBoxChanged() { if (!Hud.commandBoxOpen) keys.forceActiveFocus() }
        function onSelectRequested() { carousel.current.activate() }
        function onFocusStep(step) { carousel.current.step(step) }
    }

    // --- the open panel --------------------------------------------------------
    Item {
        id: reveal
        anchors.fill: parent
        visible: win.open
        opacity: 0
        property real grow: 0.3
        transform: Scale {
            origin.x: win.orbCenterX
            origin.y: win.orbCenterY
            xScale: reveal.grow
            yScale: reveal.grow
        }

        GlassPanel {
            objectName: "glass"
            anchors.fill: parent
            margin: win.margin
            zoom: win.zoom
            time: win.clock
        }

        Item {
            id: content
            x: win.margin
            y: win.margin
            width: Theme.size.panel_width
            height: Theme.size.panel_height
            scale: win.zoom
            transformOrigin: Item.TopLeft

            HudParticles {
                anchors.fill: parent
                anchors.margins: Theme.radius.panel / 2
                running: win.open
            }

            Header {
                id: header
                anchors { left: parent.left; right: parent.right; top: parent.top }
                height: win.headerHeight
                orbSpace: win.coreSize + win.spacing * 2
            }

            Carousel {
                id: carousel
                anchors {
                    left: parent.left; right: parent.right
                    top: header.bottom; bottom: footer.top
                    leftMargin: win.spacing * 1.5; rightMargin: win.spacing * 1.5
                    topMargin: win.spacing * 0.5; bottomMargin: win.spacing
                }
            }

            Footer {
                id: footer
                anchors {
                    left: parent.left; right: parent.right; bottom: parent.bottom
                    leftMargin: win.spacing * 1.5; rightMargin: win.spacing * 1.5; bottomMargin: win.spacing
                }
                height: 48
            }

            Toast {
                anchors { horizontalCenter: parent.horizontalCenter; bottom: footer.top; bottomMargin: 4 }
            }

            CommandBox {
                id: commandBox
                objectName: "commandBox"
                anchors { left: parent.left; right: parent.right; top: header.bottom; bottom: footer.top }
            }

            ResultCard {
                objectName: "resultView"
                anchors {
                    left: parent.left; right: parent.right; top: header.bottom
                    bottom: commandBox.bottom; bottomMargin: commandBox.occupied
                }
            }

            ConfirmSheet {
                objectName: "confirmSheet"
                anchors { left: parent.left; right: parent.right; top: header.bottom; bottom: parent.bottom }
            }
        }
    }

    ParallelAnimation {
        id: expandAnim
        NumberAnimation { target: reveal; property: "grow"; to: 1; duration: Theme.motion.slow; easing.type: Easing.OutCubic }
        NumberAnimation { target: reveal; property: "opacity"; to: 1; duration: Theme.motion.normal; easing.type: Easing.OutQuad }
    }

    ParallelAnimation {
        id: collapseAnim
        NumberAnimation { target: reveal; property: "grow"; to: 0.3; duration: Theme.motion.normal; easing.type: Easing.InCubic }
        NumberAnimation { target: reveal; property: "opacity"; to: 0; duration: Theme.motion.normal; easing.type: Easing.InQuad }
        onFinished: {
            if (!Hud.expanded) {
                win.open = false
                Hud.collapseFinished()
            }
        }
    }

    // --- the orb (always visible) ----------------------------------------------
    Orb {
        id: orb
        width: Theme.size.orb
        height: Theme.size.orb
        x: win.open ? win.orbCenterX - width / 2 : 0
        y: win.open ? win.orbCenterY - height / 2 : 0
        scale: win.open ? win.zoom : 1
        time: win.clock
        level: Hud.level
        listening: Hud.listening
        live: Hud.sensorLive
        onTapped: Hud.pointer(Hud.expanded ? "wake" : "select")
        onDragStarted: win.startSystemMove()
    }

    HudText {
        visible: Hud.showFps
        anchors { right: parent.right; top: parent.top; margins: win.open ? win.margin + 10 : 2 }
        text: Math.round(Hud.fps) + " fps"
        color: Theme.color.text_dim
        font.family: Theme.font.mono
        font.pixelSize: Theme.font.size - 2
    }

    // --gesture-debug landmarks, and the record / bench banner (hidden otherwise).
    GestureOverlay {
        x: win.x + win.width + 12
        y: win.y
    }

    // Keys go to Python, which maps them to the same events gestures and voice produce.
    // A printable key no shortcut uses starts a question in the command box.
    Item {
        id: keys
        objectName: "keys"
        focus: true
        Keys.onPressed: (event) => {
            event.accepted = Hud.key(event.key, event.modifiers, event.isAutoRepeat)
                || (!event.isAutoRepeat && (event.modifiers & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)) === 0
                    && Hud.typeAhead(event.text))
        }
    }
}
