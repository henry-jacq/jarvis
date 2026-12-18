import QtQuick
import QtQuick.Window
import Holodesk

// Panel background drawn by one shader: glass fill, scan lines, border, outer glow.
ShaderEffect {
    id: glass

    property real margin: 0
    property real zoom: 1
    property real time: 0

    readonly property size itemSize: Qt.size(width, height)
    readonly property real radius: Theme.radius.panel * zoom
    readonly property real dpr: Screen.devicePixelRatio
    readonly property color fillColor: Theme.color.panel
    readonly property real fillAlpha: Hud.opaque ? 1.0 : Theme.opacity.panel
    readonly property color borderColor: Theme.color.panel_border
    readonly property color glowColor: Theme.color.accent_glow
    readonly property real glowStrength: Theme.glow.intensity
    readonly property real glowSize: Theme.glow.size * zoom
    readonly property color lineColor: Theme.color.scanline
    readonly property real lineAlpha: Theme.opacity.scanline
    readonly property real lineSpacing: Theme.motion.line_spacing
    readonly property real bandSpeed: Theme.motion.scanline_speed
    readonly property real highlight: Theme.opacity.highlight

    fragmentShader: Qt.resolvedUrl("../shaders/glass.frag.qsb")
}
