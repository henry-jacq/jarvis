import QtQuick
import Holodesk

// Base for the panels: a heading, a body, and a highlight that Up/Down (or
// pointing, later) moves and Enter (or pinch) activates.
Item {
    id: page

    property string title
    property string subtitle
    property int count: 0
    property int currentIndex: 0
    default property alias content: body.data

    signal activated(int index)

    function step(n) {
        if (count > 0)
            currentIndex = (currentIndex + n + count) % count
    }
    function activate() {
        if (count > 0)
            activated(Math.min(currentIndex, count - 1))
        else
            activated(-1)
    }

    onCountChanged: if (currentIndex >= count) currentIndex = Math.max(0, count - 1)

    HudText {
        id: heading
        anchors { left: parent.left; top: parent.top }
        text: page.title
        font.pixelSize: Theme.font.size + 9
        font.weight: Font.Light
    }
    HudText {
        anchors { left: heading.right; leftMargin: Theme.size.spacing; baseline: heading.baseline; right: parent.right }
        text: page.subtitle
        color: Theme.color.text_dim
    }

    Item {
        id: body
        anchors { left: parent.left; right: parent.right; top: heading.bottom; bottom: parent.bottom; topMargin: Theme.size.spacing }
    }
}
