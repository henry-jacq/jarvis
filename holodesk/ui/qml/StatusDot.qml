import QtQuick
import Holodesk
import "Tones.js" as Tones

Rectangle {
    property string tone: "dim"
    width: 8
    height: 8
    radius: 4
    color: Theme.color[Tones.colorKey(tone)]
}
