import QtQuick
import Jarvis

// A QR code drawn from its dark runs ({size, runs}), in whole pixels so the modules stay
// crisp, with the four-module quiet zone scanners need. Nothing is fetched.
Rectangle {
    id: qr

    property var code: ({})
    //: The most room it may take; the code is the largest whole-pixel size that fits.
    property real side: 240

    readonly property int quiet: 4
    readonly property int modules: (code.size || 0) + quiet * 2
    readonly property int unit: Math.max(1, Math.floor(side / modules))

    visible: (code.size || 0) > 0
    width: modules * unit
    height: width
    color: Theme.color.qr_light
    antialiasing: false

    Repeater {
        model: qr.code.runs || []

        delegate: Rectangle {
            required property var modelData
            objectName: "qrRun"
            x: (modelData[0] + qr.quiet) * qr.unit
            y: (modelData[1] + qr.quiet) * qr.unit
            width: modelData[2] * qr.unit
            height: qr.unit
            color: Theme.color.qr_dark
            antialiasing: false
        }
    }
}
