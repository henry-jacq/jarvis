import QtQuick
import Holodesk

// Scrolling level bars, mirrored around the centre line.
Item {
    id: wave

    // Read the list once per update; every bar indexes this copy.
    readonly property var levels: Hud.levels
    readonly property int bars: levels.length
    readonly property real gap: 3
    readonly property color barColor: Hud.micLive ? Theme.color.danger : Theme.color.accent_glow

    Row {
        anchors.verticalCenter: parent.verticalCenter
        spacing: wave.gap

        Repeater {
            model: wave.bars

            Rectangle {
                required property int index
                // Taper towards both ends so the waveform reads as one shape.
                readonly property real envelope: 0.35 + 0.65 * Math.sin(Math.PI * (index + 0.5) / wave.bars)
                readonly property real value: wave.levels[index] || 0

                anchors.verticalCenter: parent.verticalCenter
                width: Math.max(1, (wave.width - (wave.bars - 1) * wave.gap) / wave.bars)
                height: Math.max(2, value * envelope * wave.height)
                radius: width / 2
                color: Qt.alpha(wave.barColor, 0.25 + 0.75 * value)
            }
        }
    }
}
