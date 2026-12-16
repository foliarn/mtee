import QtQuick
import QtQuick.Controls.Basic
import Mtee

// Tracklist of the playing track in the fullscreen player (plan 147, A3): its entries, the
// current one highlighted. It takes the slot of the Artist card when the track has a tracklist.
// A click seeks the playing track; a right-click on an entry opens its menu (ChapterEntryMenu), as
// in the track list. The list consumes the wheel, so it never changes page.
FullscreenCard {
    id: card

    required property var workspace
    required property var track
    readonly property var playback: workspace.playerModel
    readonly property string trackId: String(track.id || "")
    readonly property int revision: chapters.revision
    // The entries of ``entriesFor`` once ``loaded`` said so; empty until then.
    property var entries: []
    property string entriesFor: ""
    readonly property int activeIndex: entries.length > 0
        ? chapters.currentIndex(entries, playback.position) : -1
    // Last time the user moved the list (ms); the current entry is not pulled back for a while.
    property real userScrolledAt: 0

    objectName: "fullscreenChaptersCard"
    heading: "Tracklist"

    function refresh() {
        if (trackId.length > 0)
            chapters.load(trackId)
    }

    function followActive() {
        if (activeIndex < 0 || list.count === 0)
            return
        if (Date.now() - userScrolledAt < 5000)
            return
        list.positionViewAtIndex(activeIndex, ListView.Contain)
    }

    onTrackIdChanged: {
        entries = []
        entriesFor = ""
        refresh()
    }
    onRevisionChanged: refresh()
    onActiveIndexChanged: followActive()
    onEntriesChanged: followActive()
    Component.onCompleted: refresh()

    Connections {
        target: chapters
        function onLoaded(loadedId, rows) {
            if (loadedId !== card.trackId)
                return
            const next = rows || []
            if (card.entriesFor === loadedId && JSON.stringify(next) === JSON.stringify(card.entries))
                return
            card.entries = next
            card.entriesFor = loadedId
        }
    }

    Text {
        objectName: "fullscreenChaptersStatus"
        visible: card.entries.length === 0
        width: parent.width
        text: card.entriesFor === card.trackId && card.trackId.length > 0
            ? "No tracklist" : "Loading tracklist…"
        color: Theme.textMuted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSizeSecondary
    }

    ListView {
        id: list
        objectName: "fullscreenChaptersList"
        anchors.fill: parent
        visible: card.entries.length > 0
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        model: card.entries
        ScrollBar.vertical: ThinScrollBar {}

        onMovementStarted: {
            if (dragging || flicking)
                card.userScrolledAt = Date.now()
        }

        delegate: ChapterLine {
            id: line

            required property var modelData
            required property int index

            width: list.width
            time: modelData.time || ""
            title: modelData.title || ""
            artist: modelData.artist || ""
            current: index === card.activeIndex
            linked: String(modelData.trackId || "").length > 0

            onActivated: card.workspace.seek(modelData.start)
            onContextRequested: (point) => {
                const at = line.mapToItem(card, point.x, point.y)
                entryMenu.open(card, card.trackId, modelData, index, at.x, at.y)
            }
        }
    }

    // The list consumes the wheel, at its bounds too: it scrolls, and never changes the page.
    MouseArea {
        objectName: "fullscreenChaptersWheelGuard"
        anchors.fill: list
        acceptedButtons: Qt.NoButton
        onWheel: (wheel) => {
            const step = wheel.pixelDelta.y !== 0 ? wheel.pixelDelta.y : wheel.angleDelta.y * 1.5
            const max = Math.max(0, list.contentHeight - list.height)
            list.contentY = Math.max(0, Math.min(max, list.contentY - step))
            card.userScrolledAt = Date.now()
            wheel.accepted = true
        }
    }

    // The right-click menu of an entry (plan 148, C3); the same as the row tracklist's.
    ChapterEntryMenu {
        id: entryMenu
        workspace: card.workspace
        trackMenuName: "fullscreenChapterMenu"
        actionMenuName: "fullscreenChapterActionMenu"
    }
}
