import QtQuick
import Mtee

// One entry of a tracklist (plan 147): time, title and artist on one line. It is self-contained:
// the owner decides what a click does. Every entry takes a right-click: the owner opens its menu
// (ChapterEntryMenu). ``linked`` says that the entry names a library track.
// ``current`` marks the entry of the playing position: accent title, subtle background.
Item {
    id: line

    property string time: ""
    property string title: ""
    property string artist: ""
    property bool current: false
    property bool linked: false
    readonly property bool hovered: mouse.containsMouse

    signal activated()
    // ``position`` is in this entry's own coordinates.
    signal contextRequested(point position)

    objectName: "chapterLine"
    height: 28
    implicitHeight: height

    Rectangle {
        anchors.fill: parent
        radius: Theme.radiusChip
        color: line.current ? Theme.selection : line.hovered ? Theme.surface : "transparent"
    }

    Text {
        id: timeLabel
        objectName: "chapterTime"
        x: 10
        width: 56
        anchors.verticalCenter: parent.verticalCenter
        horizontalAlignment: Text.AlignRight
        text: line.time
        color: line.current ? Theme.primary : Theme.textSecondary
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSizeSecondary
        font.features: { "tnum": 1 }
    }

    Text {
        id: artistLabel
        objectName: "chapterArtist"
        visible: line.artist.length > 0
        anchors.right: parent.right
        anchors.rightMargin: 10
        anchors.verticalCenter: parent.verticalCenter
        width: Math.min(implicitWidth, line.width * 0.4)
        elide: Text.ElideRight
        text: line.artist
        color: Theme.textSecondary
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSizeSecondary
    }

    Text {
        id: titleLabel
        objectName: "chapterTitle"
        x: timeLabel.x + timeLabel.width + 12
        width: Math.max(0, line.width - x - (artistLabel.visible ? artistLabel.width + 20 : 10))
        anchors.verticalCenter: parent.verticalCenter
        elide: Text.ElideRight
        text: line.title
        color: line.current ? Theme.primary : Theme.textPrimary
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSizeSecondary
    }

    MouseArea {
        id: mouse
        objectName: "chapterMouse"
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        acceptedButtons: Qt.LeftButton | Qt.RightButton
        onClicked: (event) => {
            if (event.button === Qt.RightButton)
                line.contextRequested(Qt.point(event.x, event.y))
            else
                line.activated()
        }
    }
}
