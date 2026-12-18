import QtQuick
import Holodesk

// Text with the theme's font and colour applied.
Text {
    color: Theme.color.text
    font.family: Theme.font.family
    font.pixelSize: Theme.font.size
    elide: Text.ElideRight
}
