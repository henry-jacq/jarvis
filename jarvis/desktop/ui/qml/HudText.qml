import QtQuick
import Jarvis

// Text with the theme's font and colour applied. Always plain text: mail, calendar and
// notices are untrusted, and rich text would let them restyle themselves or load images.
Text {
    textFormat: Text.PlainText
    color: Theme.color.text
    font.family: Theme.font.family
    font.pixelSize: Theme.font.size
    elide: Text.ElideRight
}
