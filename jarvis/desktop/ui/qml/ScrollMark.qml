import QtQuick
import Jarvis

// A thin position mark at the right edge of a Flickable; hidden when everything fits.
Rectangle {
    required property Flickable flick

    visible: flick.contentHeight > flick.height + 1
    x: flick.x + flick.width + 4
    y: flick.y + flick.visibleArea.yPosition * flick.height
    width: 3
    height: Math.max(18, flick.visibleArea.heightRatio * flick.height)
    radius: 1.5
    color: Qt.alpha(Theme.color.accent_glow, 0.7)
}
