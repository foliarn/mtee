import QtQuick
import Mtee
import "columns.js" as Columns

// Track data stays separate from the trailing row actions.
Rectangle {
    id: row
    objectName: "trackRow"

    required property var track
    required property var columns
    required property var workspace
    property string groupId: ""
    property bool selected: false
    readonly property string localId: track.trackId !== undefined ? track.trackId : track.id
    readonly property bool available: track.available !== false
    property var dragTrackIds: []
    property var dragEntryIds: []
    property string dragSource: ""
    property int dragVersion: -1
    property bool dragCanAdd: false
    property int dragModifiers: 0
    property bool dragPrepared: false
    property bool dragCancelled: false
    property string dragEntryId: track.entryId || ""
    signal dragStarted()
    signal dragMoved(real x, real y)
    signal dragFinished()
    Component.onDestruction: {
        if (dragPrepared) {
            dragCancelled = true
            dragFinished()
        }
    }
    // Declared first so it sits below hitArea: a click in the table margin only clears the selection.
    MouseArea {
        objectName: "trackRowMargin"
        anchors.fill: parent
        acceptedButtons: Qt.LeftButton
        onClicked: row.marginClicked()
    }

    // Pointer input covers the table columns only, the same span as the highlight.
    Item {
        id: hitArea
        x: row.columns.padding
        width: row.width - 2 * row.columns.padding
        height: row.bandHeight
    }
    DragHandler {
        id: trackDrag
        parent: hitArea
        target: null
        acceptedButtons: Qt.LeftButton
        enabled: row.available || row.dragEntryId.length > 0
        onTranslationChanged: {
            row.dragModifiers = centroid.modifiers
            if (active) row.dragMoved(centroid.position.x + hitArea.x, centroid.position.y + hitArea.y)
        }
        onActiveChanged: {
            row.dragModifiers = centroid.modifiers
            if (active) {
                row.dragCancelled = false
                row.dragStarted()
                row.dragMoved(centroid.position.x + hitArea.x, centroid.position.y + hitArea.y)
            } else {
                row.dragFinished()
                row.dragPrepared = false
            }
        }
    }
    property bool playing: false
    property bool paused: false
    property bool current: false
    property bool inPlaylist: false
    property bool separateArtist: true
    // Set by the list while it has keyboard focus: every selected row then shows the frame.
    property bool focusFrame: false
    // Neighbour rows that are selected too; they share one block frame.
    property bool selectedAbove: false
    property bool selectedBelow: false
    readonly property real frameRight: row.width - row.columns.padding
    readonly property bool hovered: mouse.containsMouse || rowHover.hovered
        || playButton.hovered || infoButton.hovered || addButton.hovered
    signal pressed(var event)
    signal leftClicked(var event)
    signal marginClicked()
    signal activated()
    signal toggleRequested()
    signal contextRequested(real x, real y)
    signal infoRequested()
    signal playlistRequested(var anchor)
    // The tracklist (plan 147, A2). The view says whether this row is unfolded; the entries come
    // from ChaptersModel and are read when the row unfolds. The line of the row is ``bandHeight``
    // tall and every cell sits in ``band``; the tracklist hangs below it.
    property bool expanded: false
    readonly property real bandHeight: Theme.rowHeight
    readonly property bool hasChapters: { chapters.revision; return chapters.has(localId) }
    property real titleX: 0
    property var chapterEntries: []
    property bool chapterLoading: false
    readonly property int currentChapter: expanded && playing
        ? chapters.currentIndex(chapterEntries, workspace.position) : -1
    signal chaptersToggled()
    signal chapterActivated(real seconds)
    signal chapterContextRequested(var entry, int index, real x, real y)

    height: bandHeight + (chapterBlock.visible ? chapterBlock.height : 0)
    // A row without a local file is greyed cell by cell, so the badge of a plugin column and the
    // buttons of the row stay readable.
    color: "transparent"
    Accessible.name: row.track.title + (row.track.artist.length > 0 ? " — " + row.track.artist : "")

    // The line of the row: the cells are anchored to it, so a tracklist below does not move them.
    Item {
        id: band
        x: 0
        y: 0
        width: row.width
        height: row.bandHeight
    }

    // Highlight and focus frame span the table columns, not the whole viewport.
    Rectangle {
        x: row.columns.padding
        width: row.frameRight - row.columns.padding
        height: row.bandHeight
        color: row.selected ? Theme.selection : row.hovered ? Theme.surface : "transparent"
    }

    // A selected row draws only its side edges; top and bottom appear at the ends of a block,
    // so a run of selected rows reads as one frame.
    Item {
        objectName: "trackFocusFrame"
        z: 1
        x: row.columns.padding
        width: row.frameRight - row.columns.padding
        height: row.bandHeight
        readonly property bool edgeTop: !(row.selected && row.selectedAbove)
        readonly property bool edgeBottom: !(row.selected && row.selectedBelow)
        visible: row.current || (row.selected && row.focusFrame)

        Rectangle {
            x: 0; y: 0
            width: 1; height: parent.height
            color: Theme.focus
        }
        Rectangle {
            x: parent.width - 1; y: 0
            width: 1; height: parent.height
            color: Theme.focus
        }
        Rectangle {
            visible: parent.edgeTop
            x: 0; y: 0
            width: parent.width; height: 1
            color: Theme.focus
        }
        Rectangle {
            visible: parent.edgeBottom
            x: 0; y: parent.height - 1
            width: parent.width; height: 1
            color: Theme.focus
        }
    }

    MouseArea {
        id: mouse
        parent: hitArea
        anchors.fill: hitArea
        hoverEnabled: true
        acceptedButtons: Qt.LeftButton | Qt.RightButton
        onPressed: (event) => row.pressed(event)
        onDoubleClicked: (event) => { if (event.button === Qt.LeftButton) row.activated() }
        // Positions are relative to the hit area, which starts after the table margin.
        onClicked: (event) => {
            if (event.button === Qt.RightButton)
                row.contextRequested(event.x + hitArea.x, event.y + hitArea.y)
            else
                row.leftClicked(event)
        }
    }

    HoverHandler {
        id: rowHover
        parent: hitArea
    }

    IconButton {
        id: playButton
        objectName: "trackPlayButton"
        x: row.columns.padding
        anchors.verticalCenter: band.verticalCenter
        width: 32; height: 32
        visible: row.available && (row.hovered || row.playing)
        hoverBackground: false
        icon: row.playing && !row.paused ? "pause" : "play"
        iconSize: 14
        iconColor: row.playing ? Theme.primary : Theme.textPrimary
        hoverColor: row.playing ? Theme.primary : Theme.textPrimary
        tip: row.playing && !row.paused ? "Pause" : "Play"
        onClicked: row.playing ? row.toggleRequested() : row.activated()
    }

    Text {
        objectName: "trackNumber"
        x: row.columns.padding
        width: row.columns.playSlot
        anchors.verticalCenter: band.verticalCenter
        opacity: row.available ? 1 : 0.55
        visible: !playButton.visible && row.track.number !== undefined
        horizontalAlignment: Text.AlignHCenter
        text: row.track.number !== undefined ? String(row.track.number) : ""
        color: row.playing ? Theme.primary : Theme.textSecondary
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSizeSecondary
        font.features: { "tnum": 1 }
    }

    Row {
        id: rowCells
        x: row.columns.padding + row.columns.playSlot + row.columns.gap
        height: band.height
        spacing: row.columns.gap

        Repeater {
            model: row.columns.items

            delegate: Item {
                id: field
                required property var modelData
                readonly property string columnKey: modelData.key
                readonly property string displayText: {
                    const values = {
                        artist: row.track.artist,
                        album: row.track.album,
                        genre: row.track.genre,
                        bpm: row.track.bpmText !== undefined ? row.track.bpmText : row.track.bpm,
                        duration: row.track.duration,
                        bitrate: row.track.bitrateText || row.track.bitrate,
                        fileCreatedAt: row.track.fileCreatedAtText,
                        fileModifiedAt: row.track.fileModifiedAtText,
                        format: row.track.format,
                        filename: row.track.filename,
                        // A count of 0 is shown as "0", so it is passed as text.
                        playCount: row.track.playCount !== undefined ? String(row.track.playCount) : "",
                        lastPlayed: row.track.lastPlayedText
                    }
                    return String(values[columnKey] || "")
                }

                // The cell of a plugin column: a badge ({text, tone}) written by the core from the
                // column's value function.
                readonly property var pluginCell: row.track.plugin !== undefined
                    && row.track.plugin[columnKey] !== undefined ? row.track.plugin[columnKey] : null

                width: modelData.width
                height: row.bandHeight
                opacity: row.available || pluginCell !== null ? 1 : 0.55

                // A plugin cell is text: its badge sits at the left of the column (U19).
                Rectangle {
                    id: pluginBadge
                    objectName: "pluginBadge_" + field.columnKey
                    visible: field.pluginCell !== null
                    anchors.left: parent.left
                    anchors.verticalCenter: parent.verticalCenter
                    readonly property string tone: field.pluginCell ? field.pluginCell.tone : "neutral"
                    // The outline of a neutral badge, the tone colour otherwise, on a 14 % tint.
                    readonly property color toneColor: tone === "warning" ? Theme.warning
                        : tone === "secondary" ? Theme.secondary : Theme.separator
                    width: badgeText.implicitWidth + 14
                    height: 20
                    radius: Theme.badgeRadius
                    color: tone === "neutral" ? "transparent" : Qt.alpha(toneColor, 0.14)
                    border.width: 1
                    border.color: toneColor

                    Text {
                        id: badgeText
                        anchors.centerIn: parent
                        text: field.pluginCell ? field.pluginCell.text : ""
                        color: pluginBadge.tone === "neutral" ? Theme.textSecondary : pluginBadge.toneColor
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeSmall
                    }
                }

                CoverArt {
                    id: cover
                    visible: field.columnKey === "title" && row.columns.showArtwork
                    width: Theme.coverSize
                    height: Theme.coverSize
                    anchors.left: parent.left
                    anchors.verticalCenter: parent.verticalCenter
                    pattern: row.track.cover
                    source: row.track.coverUrl || ""
                }

                // The tracklist of the row hangs under the title: the title column is its indent.
                Binding {
                    when: field.columnKey === "title"
                    target: row
                    property: "titleX"
                    value: field.x + rowCells.x + (cover.visible ? Theme.coverSize + 10 : 0)
                }

                Column {
                    id: titleColumn
                    visible: field.columnKey === "title"
                    anchors.left: cover.visible ? cover.right : parent.left
                    anchors.leftMargin: cover.visible ? 10 : 0
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 2

                    Text {
                        id: titleLabel
                        width: parent.width - (chapterToggle.visible ? chapterToggle.width + 2 : 0)
                        text: row.track.title
                        elide: Text.ElideRight
                        color: row.playing ? Theme.primary : Theme.textPrimary
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeBody
                    }

                    Text {
                        visible: !row.separateArtist
                        width: parent.width
                        text: row.track.artist.length > 0 ? row.track.artist : "Unknown artist"
                        elide: Text.ElideRight
                        color: row.track.artist.length > 0 ? Theme.textSecondary : Theme.textMuted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeSecondary
                    }
                }

                // The tracklist toggle (plan 147, A2) follows the title of a track that has one. It
                // takes room from the title only, so the other columns do not move.
                IconButton {
                    id: chapterToggle
                    // One toggle per cell, only the title cell's shows; the name is the title's.
                    objectName: field.columnKey === "title" ? "trackChapters_" + row.localId : ""
                    visible: field.columnKey === "title" && row.hasChapters
                    x: titleColumn.x + Math.min(titleLabel.contentWidth, titleLabel.width) + 2
                    anchors.verticalCenter: parent.verticalCenter
                    width: 22; height: 22
                    hoverBackground: false
                    icon: row.expanded ? "chevron-down" : "chevron-right"
                    iconSize: 14
                    iconColor: row.expanded ? Theme.textPrimary : Theme.textSecondary
                    hoverColor: Theme.textPrimary
                    tip: row.expanded ? "Hide tracklist" : "Show tracklist"
                    onClicked: row.chaptersToggled()
                }

                // The Key badge stays at the left of its column when the column widens (U19).
                KeyBadge {
                    objectName: "cell_" + field.columnKey
                    visible: field.columnKey === "key"
                    anchors.left: parent.left
                    anchors.verticalCenter: parent.verticalCenter
                    key: row.track.key
                    camelot: row.track.keyCamelot !== undefined ? row.track.keyCamelot : row.track.key
                }

                // Text is anchored left, numbers right (U19); the same rule as the header titles.
                Text {
                    objectName: "cell_" + field.columnKey
                    visible: field.columnKey !== "title" && field.columnKey !== "key" && field.pluginCell === null
                    anchors.verticalCenter: parent.verticalCenter
                    width: parent.width
                    horizontalAlignment: Columns.isNumeric(field.columnKey)
                        ? Text.AlignRight : Text.AlignLeft
                    text: field.displayText.length > 0 ? field.displayText : "—"
                    elide: Text.ElideRight
                    color: field.displayText.length > 0
                        ? (row.hovered || row.selected ? Theme.textPrimary : Theme.textSecondary)
                        : Theme.textMuted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeSecondary
                    font.features: { "tnum": 1 }
                }
            }
        }
    }

    // The action cell is part of the layout: its place comes from columns.js (plan 133.2), never
    // over a column.
    Item {
        id: actionsBox
        objectName: "trackActions"
        x: row.columns.actionsX
        width: row.columns.actions
        height: row.bandHeight

        // A song that is only on the server (a plugin's TrackAvailability says "remote"): a muted
        // cloud right of the Time column (plan 145). Nothing for any other state.
        Icon {
            objectName: "trackRemoteIcon"
            visible: row.track.remoteOnly === true
            x: 0
            anchors.verticalCenter: parent.verticalCenter
            name: "cloud"
            size: 16
            color: Theme.textMuted
        }

        Row {
            width: parent.width
            height: parent.height
            spacing: 4
            layoutDirection: Qt.RightToLeft

            IconButton {
                id: addButton
                objectName: "trackAdd_" + row.track.id
                anchors.verticalCenter: parent.verticalCenter
                hoverBackground: false
                visible: row.available
                icon: row.inPlaylist ? "check" : "add-playlist"
                iconSize: 18
                iconColor: row.inPlaylist ? Theme.secondary
                    : row.hovered || row.selected ? Theme.textSecondary : Theme.textMuted
                hoverColor: Theme.secondary
                tip: "Add to playlist"
                onClicked: row.playlistRequested(addButton)
            }

            // A plugin names one button for its rows (a download, a review): the column's handler runs it.
            TextButton {
                objectName: "trackRowAction"
                visible: (row.track.rowAction || "").length > 0
                anchors.verticalCenter: parent.verticalCenter
                implicitHeight: 28
                text: row.track.rowAction || ""; kind: "ghost"
                onClicked: row.workspace.pluginUi.runRowAction(row.track)
            }
            // Only a playlist entry can be located; a row of a plugin list has no entry.
            TextButton {
                visible: !row.available && (row.track.rowAction || "").length === 0
                    && (row.track.entryId || "").length > 0
                anchors.verticalCenter: parent.verticalCenter
                text: "Locate"; kind: "ghost"
                onClicked: row.workspace.playlistModel.requestUI("locate", row.track.entryId, [row.track.id])
            }
            IconButton {
                objectName: "trackLike_" + row.track.id
                readonly property bool liked: row.workspace.revision >= 0
                    && typeof row.workspace.isLiked === "function" && row.workspace.isLiked(row.localId)
                visible: typeof row.workspace.toggleLike === "function" && row.available
                anchors.verticalCenter: parent.verticalCenter
                icon: liked ? "heart-filled" : "heart"
                iconSize: 16
                iconColor: liked ? Theme.secondary : Theme.textSecondary
                hoverColor: liked ? Theme.secondary : Theme.textPrimary
                hoverBackground: false
                tip: "Like track"
                onClicked: row.workspace.toggleLike(row.localId)
            }
            IconButton {
                id: infoButton
                objectName: "trackInfoButton"
                anchors.verticalCenter: parent.verticalCenter
                visible: row.hovered && row.available
                hoverBackground: false
                icon: "info"
                iconSize: 18
                tip: "Edit info (Ctrl+I)"
                onClicked: row.infoRequested()
            }

        }
    }

    // The entries come from ChaptersModel through ``loaded``, also when they are cached: ``load``
    // then answers at once. The row listens while it waits (``chapters.entries`` is not called from
    // QML: it overflowed the stack when a row unfolded).
    function loadChapters() {
        chapterLoading = true
        chapters.load(localId)
    }

    onExpandedChanged: if (expanded) loadChapters()
    Component.onCompleted: if (expanded) loadChapters()

    // A scan or a plugin changed the tracklists (plan 148): an open one is read again.
    Connections {
        target: chapters
        enabled: row.expanded
        function onInvalidated() { row.loadChapters() }
    }

    Connections {
        target: chapters
        enabled: row.chapterLoading
        function onLoaded(trackId, entries) {
            if (trackId === row.localId) {
                row.chapterEntries = entries
                row.chapterLoading = false
            }
        }
    }

    // The tracklist, unfolded under the row (plan 147, A2), indented to the title column.
    Column {
        id: chapterBlock
        objectName: "trackChapters_list_" + row.localId
        x: row.titleX
        y: row.bandHeight
        width: row.width - x - row.columns.padding
        visible: row.expanded && row.hasChapters

        Repeater {
            model: row.chapterEntries

            delegate: ChapterLine {
                id: entryLine
                required property var modelData
                required property int index
                width: chapterBlock.width
                time: modelData.time || ""
                title: modelData.title || ""
                artist: modelData.artist || ""
                current: index === row.currentChapter
                linked: String(modelData.trackId || "").length > 0
                onActivated: row.chapterActivated(modelData.start)
                onContextRequested: (position) => {
                    const point = entryLine.mapToItem(row, position.x, position.y)
                    row.chapterContextRequested(modelData, index, point.x, point.y)
                }
            }
        }

        Text {
            objectName: "chapterLoading"
            visible: row.chapterLoading
            x: 10
            height: 28
            verticalAlignment: Text.AlignVCenter
            text: "Loading tracklist…"
            color: Theme.textMuted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.fontSizeSecondary
        }

        Item { width: 1; height: 6 }
    }
}
