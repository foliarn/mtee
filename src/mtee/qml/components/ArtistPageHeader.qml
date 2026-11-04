import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Effects
import Mtee

// Header of an artist page of the Artists view, laid out like the playlist page: a rounded
// cover (the artist image, else a mosaic of the first tracks' covers), "Artist", the name in
// the display font, the track count and the source links, then Play, Shuffle and Like.
// A click on the cover or the name opens the Edit dialog (plan 139.6).
Item {
    id: header

    required property var workspace
    required property var tab
    required property var trackModel
    readonly property bool compact: width < 800
    readonly property int coverSize: compact ? Theme.playlistCoverCompact : Theme.playlistCoverLarge
    readonly property int playRow: 56
    // Read again when the index is rebuilt: a scan or a tag edit may change it.
    readonly property var info: { workspace.artistRevision; return workspace.artistInfo(tab.ref) }
    // Read again when the profile changes: a like, an image or a link.
    readonly property var profile: { workspace.artistProfilesRevision; return workspace.artistProfile(tab.ref) }
    readonly property string imageUrl: profile.imageUrl || ""
    readonly property var mosaic: {
        trackModel.count
        return (trackModel.rows || []).map(row => row.coverUrl).filter(Boolean).slice(0, 4)
    }
    readonly property var links: profile.links || []
    // 24 above the cover, the cover, 24, the Play row, 24 below.
    implicitHeight: 24 + coverSize + 24 + playRow + 24

    function linkIcon(kind) {
        return kind === "website" || kind === "deezer" ? "website" : "brand-" + kind
    }

    function openLink(url) {
        if (url.startsWith("http://") || url.startsWith("https://"))
            Qt.openUrlExternally(url)
    }

    function openEditor() {
        editDialog.show(header.tab.ref, header.info.name || header.tab.title)
    }

    // Soft shadow behind the cover, drawn by a rounded plate under it.
    Rectangle {
        x: cover.x
        y: cover.y
        width: cover.width
        height: cover.height
        radius: Theme.playlistCoverRadius
        color: Theme.surface
        layer.enabled: true
        layer.effect: MultiEffect {
            shadowEnabled: true
            shadowColor: "#000000"
            shadowOpacity: 0.5
            shadowBlur: 0.8
            shadowVerticalOffset: 8
        }
    }

    PlaylistCover {
        id: cover
        objectName: "artistCover"
        x: 24
        y: 24
        width: header.coverSize
        height: width
        source: ""
        covers: header.imageUrl.length > 0 ? [] : header.mosaic
        opacity: coverHit.containsMouse ? 0.85 : 1.0
        layer.enabled: true
        layer.effect: MultiEffect {
            maskEnabled: true
            maskSource: coverMask
        }

        // The artist image, centre-cropped to the square cover.
        Image {
            objectName: "artistImage"
            anchors.fill: parent
            visible: header.imageUrl.length > 0
            source: header.imageUrl
            fillMode: Image.PreserveAspectCrop
            asynchronous: true
            smooth: true
        }
    }

    MouseArea {
        id: coverHit
        objectName: "artistCoverHit"
        x: cover.x
        y: cover.y
        width: cover.width
        height: cover.height
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: header.openEditor()
    }

    // Rounds the cover like the plate behind it.
    Item {
        id: coverMask
        x: cover.x
        y: cover.y
        width: cover.width
        height: cover.height
        visible: false
        layer.enabled: true

        Rectangle {
            anchors.fill: parent
            radius: Theme.playlistCoverRadius
        }
    }

    Column {
        id: texts
        x: cover.x + cover.width + 24
        y: cover.y + cover.height - height
        width: header.width - x - 24
        spacing: 8

        Text {
            objectName: "artistKind"
            text: "Artist"
            color: Theme.textPrimary
            font.family: Theme.fontFamily
            font.pixelSize: Theme.fontSizeSecondary
            font.weight: Font.DemiBold
        }

        Text {
            id: titleText
            objectName: "artistTitleText"
            width: parent.width
            text: header.info.name || header.tab.title
            color: nameHit.containsMouse ? Theme.primary : Theme.textPrimary
            font.family: Theme.displayFontFamily
            font.weight: Theme.displayFontWeight
            font.pixelSize: header.compact ? Theme.playlistTitleCompact : Theme.playlistTitleLarge
            font.letterSpacing: -0.02 * (header.compact ? Theme.playlistTitleCompact : Theme.playlistTitleLarge)
            fontSizeMode: Text.HorizontalFit
            minimumPixelSize: Theme.playlistTitleMin
            maximumLineCount: 1
            elide: Text.ElideRight

            MouseArea {
                id: nameHit
                objectName: "artistNameHit"
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: header.openEditor()
            }
        }

        Text {
            objectName: "artistTrackCount"
            width: parent.width
            text: header.info.trackCount + (header.info.trackCount === 1 ? " track" : " tracks")
                + ((header.trackModel.hiddenCount || 0) > 0 ? "  ·  " + header.trackModel.hiddenCount + " hidden" : "")
            elide: Text.ElideRight
            color: Theme.textSecondary
            font.family: Theme.fontFamily
            font.pixelSize: Theme.fontSizeSecondary
        }

        // Source links (plan 139, decision 11): one 24 px button per link, hidden when none.
        Row {
            objectName: "artistSources"
            visible: header.links.length > 0
            height: visible ? 24 : 0
            spacing: 8

            Repeater {
                model: header.links

                delegate: IconButton {
                    required property var modelData
                    required property int index
                    objectName: "artistLink_" + index
                    width: 24
                    height: 24
                    radius: 4
                    icon: header.linkIcon(modelData.id)
                    iconSize: 16
                    iconColor: Theme.textSecondary
                    hoverColor: Theme.textPrimary
                    tip: modelData.label
                    onClicked: header.openLink(modelData.url)
                }
            }
        }
    }

    Row {
        x: 24
        anchors.bottom: parent.bottom
        anchors.bottomMargin: 24
        spacing: 16

        IconButton {
            objectName: "artistPlay"
            width: 56
            height: 56
            icon: "play"
            iconSize: 24
            iconColor: Theme.editor
            color: Theme.primary
            radius: width / 2
            hoverColor: Theme.editor
            tip: "Play the tracks of this artist"
            onClicked: header.workspace.playArtistRows(header.tab.ref, header.trackModel.rows, false)
        }

        IconButton {
            objectName: "artistShuffle"
            width: 56
            height: 56
            radius: width / 2
            icon: "shuffle"
            iconSize: 24
            tip: "Shuffle the tracks of this artist"
            onClicked: header.workspace.playArtistRows(header.tab.ref, header.trackModel.rows, true)
        }

        IconButton {
            objectName: "artistLikeButton"
            readonly property bool liked: header.profile.liked
            width: 56
            height: 56
            radius: width / 2
            icon: liked ? "heart-filled" : "heart"
            iconSize: 24
            iconColor: liked ? Theme.secondary : Theme.textPrimary
            hoverColor: liked ? Theme.secondary : Theme.textPrimary
            tip: liked ? "Unlike" : "Like"
            onClicked: header.workspace.toggleArtistLike(header.tab.ref)
        }
    }

    ArtistEditDialog {
        id: editDialog
        workspace: header.workspace
        parent: Overlay.overlay
    }
}
