import QtQuick
import QtQuick.Window
import Jarvis

// Gesture debug overlay (--gesture-debug) and the record / bench banner.
// Draws landmark coordinates from GestureDebug; camera images never reach the UI.
Window {
    id: overlay

    readonly property bool showHands: GestureDebug.active
    readonly property bool showBanner: GestureDebug.banner !== ""
    readonly property real pad: Theme.size.spacing

    objectName: "gestureOverlay"
    visible: showHands || showBanner
    width: 300
    height: showHands ? 300 : 120
    title: qsTr("Jarvis gestures")
    color: "transparent"
    flags: Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint

    Rectangle {
        anchors.fill: parent
        radius: Theme.radius.panel
        color: Qt.alpha(Theme.color.panel, Theme.opacity.panel)
        border.width: 1
        border.color: Qt.alpha(GestureDebug.armed ? Theme.color.accent_glow : Theme.color.accent_soft, 0.8)
    }

    // Banner: RECORDING <name> / BENCH, with a seconds counter.
    Column {
        id: banner
        visible: overlay.showBanner
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: overlay.pad }
        spacing: 2

        HudText {
            objectName: "gestureBanner"
            width: parent.width
            text: GestureDebug.banner
            color: Theme.color.danger
            font.pixelSize: Theme.font.size + 6
            font.letterSpacing: 1.5
            elide: Text.ElideRight
        }
        HudText {
            objectName: "gestureCountdown"
            visible: GestureDebug.countdown >= 0
            text: GestureDebug.countdown + " s"
            color: Theme.color.text
            font.family: Theme.font.mono
            font.pixelSize: Theme.font.size + 14
        }
    }

    // Hands: bones and the 21 points per hand, mirrored like a mirror.
    Item {
        id: stage
        visible: overlay.showHands
        anchors {
            left: parent.left; right: parent.right; bottom: status.top
            top: overlay.showBanner ? banner.bottom : parent.top
            margins: overlay.pad
        }

        Canvas {
            id: bones
            anchors.fill: parent
            onPaint: {
                const ctx = getContext("2d")
                ctx.reset()
                ctx.strokeStyle = Theme.color.accent_soft
                ctx.lineWidth = 2
                const segs = GestureDebug.segments
                for (let i = 0; i < segs.length; i++) {
                    const s = segs[i]
                    ctx.beginPath()
                    ctx.moveTo(s[0] * width, s[1] * height)
                    ctx.lineTo(s[2] * width, s[3] * height)
                    ctx.stroke()
                }
            }
            Connections {
                target: GestureDebug
                function onChanged() { bones.requestPaint() }
            }
        }

        Repeater {
            model: GestureDebug.points
            delegate: Rectangle {
                objectName: "landmark"
                required property var modelData
                width: 6
                height: 6
                radius: 3
                x: modelData.x * stage.width - 3
                y: modelData.y * stage.height - 3
                color: modelData.hand > 0 ? Theme.color.success : Theme.color.accent
            }
        }
    }

    Column {
        id: status
        visible: overlay.showHands
        anchors { left: parent.left; right: parent.right; bottom: parent.bottom; margins: overlay.pad }
        spacing: 2

        HudText {
            objectName: "gestureStatus"
            text: (GestureDebug.armed ? qsTr("ARMED %1 s").arg(GestureDebug.armedLeft.toFixed(1)) : qsTr("DISARMED"))
                  + "  ·  " + GestureDebug.pose.toUpperCase()
            color: GestureDebug.armed ? Theme.color.accent_glow : Theme.color.text_dim
            font.family: Theme.font.mono
            font.pixelSize: Theme.font.size - 2
        }
        HudText {
            text: qsTr("last: %1   p50 %2 ms   p95 %3 ms")
                  .arg(GestureDebug.lastGesture || "-")
                  .arg(GestureDebug.p50.toFixed(1))
                  .arg(GestureDebug.p95.toFixed(1))
            color: Theme.color.text_dim
            font.family: Theme.font.mono
            font.pixelSize: Theme.font.size - 3
        }
    }
}
