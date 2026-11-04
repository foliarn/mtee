import QtQuick
import QtQuick.Controls.Basic
import Mtee

// Sidebar of the Artists activity: the artists of the core index, with a search on their
// names and the number of tracks of each. A click opens the artist page as an editor tab.
Item {
    id: pane

    required property var workspace
    readonly property var artists: pane.workspace.artistList
    readonly property string activeKey: {
        const groups = pane.workspace.groups
        if (groups.length === 0)
            return ""
        const active = pane.workspace.activeTabId
        return active.indexOf("artist:") === 0 ? active.slice("artist:".length) : ""
    }

    function artistsText(count) {
        return count === 1 ? "1 artist" : count + " artists"
    }

    objectName: "artistsPane"

    // The title opens the Artists list page (plan 139.4).
    PaneHeader {
        id: header
        width: parent.width
        title: "Artists"
        titleClickable: true
        onTitleClicked: pane.workspace.openArtistList()
    }

    Rectangle {
        id: searchBox
        anchors.top: header.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.leftMargin: 12
        anchors.rightMargin: 12
        height: 30
        color: searchInput.activeFocus ? Theme.editor : Theme.chrome
        border.width: 1
        border.color: searchInput.activeFocus ? Theme.focus : Theme.separator

        Icon {
            id: searchIcon
            x: 8
            anchors.verticalCenter: parent.verticalCenter
            name: "search"
            size: 14
            color: Theme.textMuted
        }

        TextInput {
            id: searchInput
            objectName: "artistSearch"
            anchors.left: searchIcon.right
            anchors.right: parent.right
            anchors.leftMargin: 8
            anchors.rightMargin: 8
            anchors.verticalCenter: parent.verticalCenter
            color: Theme.textPrimary
            selectionColor: Theme.primary
            selectedTextColor: Theme.textOnColor
            font.family: Theme.fontFamily
            font.pixelSize: Theme.fontSizeSecondary
            selectByMouse: true
            clip: true
            onTextEdited: pane.artists.setFilterText(text)
            Keys.onEscapePressed: { text = ""; pane.artists.setFilterText(""); focus = false }
            Component.onCompleted: text = pane.artists.filterText

            Text {
                anchors.verticalCenter: parent.verticalCenter
                visible: searchInput.text.length === 0
                text: "Search artists"
                color: Theme.textMuted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeSecondary
            }
        }
    }

    Text {
        id: countLine
        objectName: "artistCount"
        anchors.top: searchBox.bottom
        anchors.left: parent.left
        anchors.leftMargin: 16
        anchors.topMargin: 10
        text: pane.artists.count === pane.artists.totalCount
            ? pane.artistsText(pane.artists.totalCount)
            : pane.artists.count + " of " + pane.artistsText(pane.artists.totalCount)
        color: Theme.textMuted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSizeCaption
    }

    // The order of the list, on the count line (plan 132.5); the choice is saved with the workspace.
    CycleButton {
        id: sortChoice
        objectName: "artistSort"
        labelled: true
        anchors.verticalCenter: countLine.verticalCenter
        anchors.right: parent.right
        anchors.rightMargin: 10
        options: [
            {key: "name", label: "A–Z"},
            {key: "nameDesc", label: "Z–A"},
            {key: "mostTracks", label: "Most tracks"},
            {key: "fewestTracks", label: "Fewest tracks"},
            {key: "mostPlayed", label: "Most played"},
            {key: "fewestPlayed", label: "Fewest played"}
        ]
        currentKey: pane.artists ? pane.artists.sortMode : "name"
        onChosen: (key) => pane.artists.setSortMode(key)
    }

    // "Liked artists only" (plan 139.4): a heart on the count line, left of the sort choice.
    IconButton {
        objectName: "artistLikedFilter"
        anchors.verticalCenter: countLine.verticalCenter
        anchors.right: sortChoice.left
        anchors.rightMargin: 2
        width: 24
        height: 24
        icon: pane.artists && pane.artists.likedOnly ? "heart-filled" : "heart"
        iconSize: 14
        iconColor: pane.artists && pane.artists.likedOnly ? Theme.secondary : Theme.textMuted
        hoverColor: pane.artists && pane.artists.likedOnly ? Theme.secondary : Theme.textPrimary
        hoverBackground: false
        tip: "Liked artists only"
        onClicked: pane.artists.setLikedOnly(!pane.artists.likedOnly)
    }

    Text {
        objectName: "artistsEmpty"
        anchors.top: countLine.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.leftMargin: 16
        anchors.rightMargin: 16
        anchors.topMargin: 12
        visible: pane.artists.totalCount === 0
        wrapMode: Text.WordWrap
        text: "No artists yet. Artists come from the Artist tag of your files."
        color: Theme.textSecondary
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSizeSecondary
    }

    ListView {
        WheelScrollHandler { flickable: artistList }
        id: artistList
        objectName: "artistList"
        anchors.top: countLine.bottom
        anchors.topMargin: 6
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        model: pane.artists
        ScrollBar.vertical: ThinScrollBar {}

        delegate: Rectangle {
            id: artistRow

            required property var modelData
            readonly property bool current: modelData.key === pane.activeKey

            objectName: "artistRow_" + modelData.key
            width: ListView.view.width
            height: 32
            color: current ? Theme.selection : hit.containsMouse ? Theme.surface : "transparent"

            Rectangle {
                visible: artistRow.current
                width: 2
                height: parent.height
                color: Theme.primary
            }

            Text {
                x: 16
                anchors.verticalCenter: parent.verticalCenter
                // A liked artist leaves room for its heart (see likedHeart).
                width: parent.width - 64 - (artistRow.modelData.liked ? 20 : 0)
                text: artistRow.modelData.name
                elide: Text.ElideRight
                color: artistRow.current ? Theme.textPrimary : Theme.textSecondary
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeSecondary
            }

            Text {
                id: trackCount
                anchors.right: parent.right
                anchors.rightMargin: 16
                anchors.verticalCenter: parent.verticalCenter
                text: artistRow.modelData.trackCount
                color: Theme.textMuted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeSmall
            }

            // A filled heart after a liked artist's name, left of its track count (plan 139.4).
            Icon {
                id: likedHeart
                objectName: "artistLiked_" + artistRow.modelData.key
                visible: artistRow.modelData.liked
                anchors.right: trackCount.left
                anchors.rightMargin: 8
                anchors.verticalCenter: parent.verticalCenter
                name: "heart-filled"
                size: 12
                color: Theme.secondary
            }

            MouseArea {
                id: hit
                anchors.fill: parent
                hoverEnabled: true
                onClicked: pane.workspace.openArtistPage(artistRow.modelData.key, artistRow.modelData.name)
            }
        }
    }
}
