import QtQuick
import QtQuick.Controls.Basic
import Mtee
import "../components"

// The Artists list page, an editor tab (tab kind "artistList", plan 139.5). It is laid out like a
// playlist's track list: the heading block, the toolbar on the right (search first), a column row
// and the rows. The Artwork view shows a grid of covers with the names under them. The sort is the
// saved one of the Artists sidebar; the search and the Liked filter are this page's own.
Rectangle {
    id: page

    required property var workspace
    // The tab shown in this window; its saved view ("list" or "artwork") is read from it.
    property var tab: null
    property int bottomInset: 0

    objectName: "artistListView"
    color: Theme.editor

    readonly property string tabId: page.tab && page.tab.id ? String(page.tab.id) : "artistList"
    readonly property bool artwork: page.tab !== null && page.tab.view === "artwork"
    // The list of this page, made by the workspace once (null when no artist index is attached).
    readonly property var model: typeof page.workspace.artistListPage === "function"
        ? page.workspace.artistListPage() : null
    readonly property int count: page.model ? page.model.count : 0
    readonly property int totalCount: page.model ? page.model.totalCount : 0
    readonly property string sortMode: page.model ? page.model.sortMode : "name"
    property bool searchOpen: false

    // Column metrics: the same padding and gaps as the track list (columns.js callers).
    readonly property int pad: width < 600 ? 12 : 24
    readonly property int gapW: width < 600 ? 10 : 16
    readonly property int numberWidth: 32
    readonly property int tracksWidth: 88
    readonly property int playsWidth: 88
    readonly property int actionWidth: 32
    readonly property int nameWidth: Math.max(120, width - 2 * pad - numberWidth - tracksWidth
        - playsWidth - actionWidth - 4 * gapW)

    // A header names the two sort directions of its column: the first is the one a first click uses.
    readonly property var sortPairs: ({
        "name": ["name", "nameDesc"],
        "tracks": ["mostTracks", "fewestTracks"],
        "plays": ["mostPlayed", "fewestPlayed"]
    })

    // The artist of the open menu, kept as it was when the menu opened.
    property var menuArtist: ({ "key": "", "name": "", "liked": false })

    function artistsText(n) {
        return n === 1 ? "1 artist" : n + " artists"
    }

    function sortColumnOf(mode) {
        for (const column of Object.keys(page.sortPairs))
            if (page.sortPairs[column].indexOf(mode) >= 0)
                return column
        return ""
    }

    // Clicking the column of the current sort reverses it; any other column takes its first direction.
    function headerClicked(column) {
        if (!page.model)
            return
        const pair = page.sortPairs[column]
        page.model.setSortMode(page.sortMode === pair[0] ? pair[1] : pair[0])
    }

    function openArtist(artist) {
        page.workspace.openArtistPage(artist.key, artist.name)
    }

    function openMenu(artist, anchorItem, x, y) {
        page.menuArtist = artist
        menu.popup(anchorItem, x, y)
    }

    // The Edit dialog (plan 139.6) is loaded on the first use, so that the page needs it only then.
    function editArtist(artist) {
        if (!editLoader.item)
            editLoader.source = "../components/ArtistEditDialog.qml"
        const dialog = editLoader.item
        if (!dialog)
            return
        dialog.workspace = page.workspace
        dialog.parent = Overlay.overlay
        dialog.show(artist.key, artist.name)
    }

    // The heading block: the section label, the title and the count, as in a playlist or folder page.
    Item {
        id: heading
        anchors.top: parent.top
        anchors.left: parent.left
        anchors.right: parent.right
        height: 92

        Column {
            x: page.pad
            anchors.bottom: parent.bottom
            anchors.bottomMargin: 14
            spacing: 2

            SectionLabel {
                text: "Library"
            }

            Row {
                spacing: 14

                Text {
                    id: title
                    text: "Artists"
                    color: Theme.textPrimary
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeHeading
                    font.weight: Font.Bold
                }

                Text {
                    objectName: "artistListSummary"
                    anchors.baseline: title.baseline
                    text: page.count === page.totalCount
                        ? page.artistsText(page.totalCount)
                        : page.count + " of " + page.artistsText(page.totalCount)
                    color: Theme.textSecondary
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeSecondary
                }
            }
        }

        // The search is the first child: it grows to the left, so the buttons keep their place (plan 139.7).
        Row {
            anchors.right: parent.right
            anchors.rightMargin: page.pad - 6
            anchors.bottom: parent.bottom
            anchors.bottomMargin: 14
            spacing: 6

            SearchField {
                id: search
                objectName: "artistListSearch"
                open: page.searchOpen
                onOpenChanged: page.searchOpen = open
                expandedWidth: Math.min(220, page.width * 0.25)
                fieldObjectName: "artistListSearchField"
                buttonObjectName: "artistListSearchButton"
                placeholder: "Search artists"
                tip: "Search artists"
                text: page.model ? page.model.filterText : ""
                onEdited: (typed) => {
                    if (page.model)
                        page.model.setFilterText(typed)
                }
            }

            FilterChip {
                objectName: "artistListLiked"
                anchors.verticalCenter: parent.verticalCenter
                text: "Liked"
                checked: page.model ? page.model.likedOnly : false
                onToggled: {
                    if (page.model)
                        page.model.setLikedOnly(!page.model.likedOnly)
                }
            }

            IconButton {
                objectName: "artistListListButton"
                icon: "list"
                iconSize: 18
                active: !page.artwork
                tip: "List"
                onClicked: page.workspace.setTabView(page.tabId, "list")
            }

            IconButton {
                objectName: "artistListArtworkButton"
                icon: "grid"
                iconSize: 18
                active: page.artwork
                tip: "Artwork"
                onClicked: page.workspace.setTabView(page.tabId, "artwork")
            }
        }
    }

    // The column row: the number, the artist, the tracks, the plays and the (empty) like column.
    Item {
        id: columnHeader
        objectName: "artistListColumns"
        anchors.top: heading.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        height: 32
        visible: !page.artwork

        Rectangle {
            anchors.fill: parent
            color: Theme.windowSurface
        }

        Row {
            x: page.pad
            height: parent.height
            spacing: page.gapW

            Text {
                width: page.numberWidth
                height: parent.height
                horizontalAlignment: Text.AlignHCenter
                verticalAlignment: Text.AlignVCenter
                text: "#"
                color: Theme.textSecondary
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeSecondary
            }

            HeaderCell {
                objectName: "artistListHeader_name"
                width: page.nameWidth
                label: "Artist"
                column: "name"
            }

            HeaderCell {
                objectName: "artistListHeader_tracks"
                width: page.tracksWidth
                label: "Tracks"
                column: "tracks"
                alignRight: true
            }

            HeaderCell {
                objectName: "artistListHeader_plays"
                width: page.playsWidth
                label: "Plays"
                column: "plays"
                alignRight: true
            }

            Item {
                width: page.actionWidth
                height: parent.height
            }
        }

        Rectangle {
            anchors.bottom: parent.bottom
            x: page.pad
            width: parent.width - 2 * page.pad
            height: 1
            color: Theme.separator
        }
    }

    // A header cell: its label, and an arrow when its column is the sort. A click sorts by it.
    component HeaderCell: Item {
        id: cell

        property string label: ""
        property string column: ""
        property bool alignRight: false
        readonly property bool sorted: page.sortColumnOf(page.sortMode) === cell.column

        height: parent ? parent.height : 32

        Row {
            anchors.verticalCenter: parent.verticalCenter
            anchors.right: cell.alignRight ? parent.right : undefined
            spacing: 4
            layoutDirection: cell.alignRight ? Qt.RightToLeft : Qt.LeftToRight

            Text {
                anchors.verticalCenter: parent.verticalCenter
                text: cell.label
                color: cell.sorted || hit.containsMouse ? Theme.textPrimary : Theme.textSecondary
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeSmall
            }

            Icon {
                visible: cell.sorted
                anchors.verticalCenter: parent.verticalCenter
                name: page.sortMode === page.sortPairs[cell.column][0] ? "arrow-up" : "arrow-down"
                size: 12
                color: Theme.primary
            }
        }

        MouseArea {
            id: hit
            anchors.fill: parent
            hoverEnabled: true
            acceptedButtons: Qt.LeftButton
            cursorShape: Qt.PointingHandCursor
            onClicked: page.headerClicked(cell.column)
        }
    }

    // The rows: the same row height and table span as a track row, with the cover and the name.
    ListView {
        id: list
        objectName: "artistListRows"
        visible: !page.artwork
        anchors.top: columnHeader.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        model: page.artwork ? null : page.model
        ScrollBar.vertical: ThinScrollBar {}

        WheelScrollHandler {
            flickable: list
        }

        footer: Item {
            width: list.width
            height: page.bottomInset + 28
        }

        delegate: Rectangle {
            id: artistRow

            required property var modelData
            required property int index

            objectName: "artistListRow_" + modelData.key
            width: ListView.view.width
            height: Theme.rowHeight
            color: "transparent"

            Rectangle {
                x: page.pad
                width: artistRow.width - 2 * page.pad
                height: parent.height
                color: rowMouse.containsMouse ? Theme.surface : "transparent"
            }

            MouseArea {
                id: rowMouse
                anchors.fill: parent
                hoverEnabled: true
                acceptedButtons: Qt.LeftButton | Qt.RightButton
                onClicked: (event) => {
                    if (event.button === Qt.RightButton)
                        page.openMenu(artistRow.modelData, artistRow, event.x, event.y)
                    else
                        page.openArtist(artistRow.modelData)
                }
            }

            Row {
                x: page.pad
                height: parent.height
                spacing: page.gapW

                Text {
                    width: page.numberWidth
                    height: parent.height
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                    text: String(artistRow.index + 1)
                    color: Theme.textSecondary
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeSecondary
                    font.features: { "tnum": 1 }
                }

                Item {
                    width: page.nameWidth
                    height: parent.height

                    PlaylistCover {
                        id: thumb
                        width: Theme.coverSize
                        height: Theme.coverSize
                        anchors.left: parent.left
                        anchors.verticalCenter: parent.verticalCenter
                        source: artistRow.modelData.imageUrl || ""
                        covers: artistRow.modelData.imageUrl ? [] : artistRow.modelData.covers
                    }

                    Text {
                        anchors.left: thumb.right
                        anchors.leftMargin: 10
                        anchors.right: parent.right
                        anchors.verticalCenter: parent.verticalCenter
                        text: artistRow.modelData.name
                        elide: Text.ElideRight
                        color: Theme.textPrimary
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeBody
                    }
                }

                Text {
                    objectName: "artistListTracks_" + artistRow.modelData.key
                    width: page.tracksWidth
                    height: parent.height
                    horizontalAlignment: Text.AlignRight
                    verticalAlignment: Text.AlignVCenter
                    text: String(artistRow.modelData.trackCount)
                    color: Theme.textSecondary
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeSecondary
                    font.features: { "tnum": 1 }
                }

                Text {
                    objectName: "artistListPlays_" + artistRow.modelData.key
                    width: page.playsWidth
                    height: parent.height
                    horizontalAlignment: Text.AlignRight
                    verticalAlignment: Text.AlignVCenter
                    text: String(artistRow.modelData.plays)
                    color: Theme.textSecondary
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeSecondary
                    font.features: { "tnum": 1 }
                }

                Item {
                    width: page.actionWidth
                    height: parent.height

                    IconButton {
                        objectName: "artistListLike_" + artistRow.modelData.key
                        anchors.centerIn: parent
                        icon: artistRow.modelData.liked ? "heart-filled" : "heart"
                        iconSize: 16
                        iconColor: artistRow.modelData.liked ? Theme.secondary : Theme.textSecondary
                        hoverColor: artistRow.modelData.liked ? Theme.secondary : Theme.textPrimary
                        hoverBackground: false
                        tip: artistRow.modelData.liked ? "Unlike artist" : "Like artist"
                        onClicked: page.model.toggleLike(artistRow.modelData.key)
                    }
                }
            }
        }
    }

    // The Artwork view: a grid of covers (image or mosaic), the name and the count under each.
    GridView {
        id: grid
        objectName: "artistListGrid"
        visible: page.artwork
        anchors.top: heading.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        anchors.leftMargin: page.pad - 8
        anchors.rightMargin: page.pad - 8
        readonly property int perRow: Math.max(2, Math.floor(width / 196))
        cellWidth: Math.floor(width / perRow)
        cellHeight: cellWidth + 58
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        model: page.artwork ? page.model : null
        ScrollBar.vertical: ThinScrollBar {}

        WheelScrollHandler {
            flickable: grid
        }

        footer: Item {
            width: grid.width
            height: page.bottomInset + 28
        }

        delegate: Rectangle {
            id: tile

            required property var modelData

            objectName: "artistListTile_" + modelData.key
            width: grid.cellWidth
            height: grid.cellHeight
            color: tileMouse.containsMouse ? Theme.surface : "transparent"

            PlaylistCover {
                id: tileArt
                x: 8
                y: 8
                width: tile.width - 16
                height: width
                source: tile.modelData.imageUrl || ""
                covers: tile.modelData.imageUrl ? [] : tile.modelData.covers
            }

            Column {
                anchors.top: tileArt.bottom
                anchors.topMargin: 8
                x: 8
                width: tile.width - 16
                spacing: 2

                Text {
                    width: parent.width
                    text: tile.modelData.name
                    elide: Text.ElideRight
                    color: Theme.textPrimary
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeBody
                }

                Text {
                    width: parent.width
                    text: tile.modelData.trackCount === 1 ? "1 track" : tile.modelData.trackCount + " tracks"
                    elide: Text.ElideRight
                    color: Theme.textSecondary
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeSecondary
                }
            }

            MouseArea {
                id: tileMouse
                anchors.fill: parent
                hoverEnabled: true
                acceptedButtons: Qt.LeftButton | Qt.RightButton
                onClicked: (event) => {
                    if (event.button === Qt.RightButton)
                        page.openMenu(tile.modelData, tile, event.x, event.y)
                    else
                        page.openArtist(tile.modelData)
                }
            }
        }
    }

    // Empty states, centred under the column row (or the heading in the Artwork view).
    Text {
        objectName: "artistListEmpty"
        visible: page.count === 0
        anchors.top: columnHeader.bottom
        anchors.topMargin: 48
        anchors.horizontalCenter: parent.horizontalCenter
        width: Math.min(360, page.width - 2 * page.pad)
        horizontalAlignment: Text.AlignHCenter
        wrapMode: Text.WordWrap
        text: page.totalCount === 0 ? "No artists yet" : "No matching artist"
        color: Theme.textSecondary
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSizeBody
    }

    // The menu of a row or a tile: the artist it was opened for.
    AppMenu {
        id: menu
        objectName: "artistListMenu"

        AppMenuItem {
            objectName: "artistListMenuOpen"
            text: "Open"
            onTriggered: page.openArtist(page.menuArtist)
        }

        AppMenuItem {
            objectName: "artistListMenuEdit"
            text: "Edit…"
            onTriggered: page.editArtist(page.menuArtist)
        }

        AppMenuItem {
            objectName: "artistListMenuLike"
            text: page.menuArtist.liked ? "Unlike" : "Like"
            onTriggered: page.model.toggleLike(page.menuArtist.key)
        }

        AppMenuSeparator {}

        AppMenuItem {
            objectName: "artistListMenuPlay"
            text: "Play"
            onTriggered: page.workspace.playArtist(page.menuArtist.key, false)
        }

        AppMenuItem {
            objectName: "artistListMenuShuffle"
            text: "Shuffle"
            onTriggered: page.workspace.playArtist(page.menuArtist.key, true)
        }
    }

    Loader {
        id: editLoader
        objectName: "artistListEditLoader"
    }
}
