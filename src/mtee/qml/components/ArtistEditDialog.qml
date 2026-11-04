import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Dialogs
import QtQuick.Effects
import Mtee

// Edit dialog of an artist page (plan 139.6): name, image, source links. Nothing is written
// before Save. Save checks the name first, then writes the links and the image, then renames
// (a merge asks first). Errors stay in the dialog.
Dialog {
    id: dialog
    objectName: "artistEditDialog"

    required property var workspace
    property string artistKey: ""
    property string currentName: ""
    property string currentImageUrl: ""
    property var linkItems: []
    property string pendingImage: ""
    property bool pendingRemove: false
    property string errorText: ""
    property string linkError: ""
    property string mergeName: ""
    property var mergePreview: ({})

    readonly property string imagePreview: pendingRemove ? "" : (pendingImage.length > 0 ? pendingImage : currentImageUrl)

    modal: true
    focus: true
    width: Math.min(520, parent ? parent.width - 48 : 520)
    anchors.centerIn: parent
    padding: 24
    title: ""
    standardButtons: Dialog.NoButton
    closePolicy: Popup.CloseOnEscape

    background: Rectangle {
        radius: Theme.radiusWindow
        color: Theme.editor
        border.width: 1
        border.color: Theme.separator
    }

    // "1 track" or "3 tracks": the count with its noun in the singular or the plural.
    function countOf(count, singular, plural) {
        return count + " " + (Number(count) === 1 ? singular : plural)
    }

    function show(key, name) {
        const profile = dialog.workspace.artistProfile(key)
        artistKey = key
        currentName = name
        currentImageUrl = profile.imageUrl || ""
        linkItems = (profile.links || []).slice()
        pendingImage = ""
        pendingRemove = false
        errorText = ""
        linkError = ""
        nameField.text = name
        linkField.text = ""
        open()
        nameField.forceActiveFocus()
        nameField.selectAll()
    }

    function addLink() {
        const text = linkField.text.trim()
        if (text.length === 0)
            return
        const result = dialog.workspace.recognizeArtistLink(text)
        if (!result.ok) {
            linkError = "Only http and https links are accepted."
            return
        }
        linkField.text = ""
        linkError = ""
        if (linkItems.some(item => item.url === result.url))
            return
        linkItems = linkItems.concat([{ "id": result.id, "label": result.label, "url": result.url }])
    }

    function removeLink(index) {
        linkItems = linkItems.filter((item, position) => position !== index)
    }

    function save() {
        errorText = ""
        const newName = nameField.text.trim()
        const preview = dialog.workspace.artistRenamePreview(artistKey, newName)
        if (!preview.ok) {
            errorText = preview.error
            return
        }
        const links = dialog.workspace.setArtistLinks(artistKey, linkItems.map(item => item.url))
        if (!links.ok) {
            errorText = links.error
            return
        }
        if (pendingImage.length > 0) {
            const image = dialog.workspace.setArtistImage(artistKey, pendingImage)
            if (!image.ok) {
                errorText = image.error
                return
            }
            pendingImage = ""
            currentImageUrl = dialog.workspace.artistProfile(artistKey).imageUrl || ""
        } else if (pendingRemove) {
            const removed = dialog.workspace.removeArtistImage(artistKey)
            if (!removed.ok) {
                errorText = removed.error
                return
            }
            pendingRemove = false
            currentImageUrl = ""
        }
        if (preview.unchanged) {
            close()
            return
        }
        if (preview.merge) {
            mergeName = newName
            mergePreview = preview
            mergeConfirm.open()
            return
        }
        dialog.workspace.renameArtist(artistKey, newName)
        close()
    }

    FileDialog {
        id: imageDialog
        title: "Choose an artist image"
        nameFilters: ["Images (*.png *.jpg *.jpeg *.webp)"]
        onAccepted: {
            dialog.pendingImage = String(selectedFile)
            dialog.pendingRemove = false
        }
    }

    ConfirmDialog {
        id: mergeConfirm
        objectName: "artistMergeConfirm"
        title: "Merge into " + dialog.mergePreview.targetName + "?"
        text: dialog.mergePreview.targetName + " already exists (" + dialog.countOf(dialog.mergePreview.targetTracks, "track", "tracks")
            + "). The " + dialog.countOf(dialog.mergePreview.tracks, "track", "tracks") + " of " + dialog.currentName
            + " will be credited to " + dialog.mergePreview.targetName + ". This changes the Artist tag of "
            + dialog.countOf(dialog.mergePreview.tracks, "file", "files") + "."
        buttons: [
            { "key": "cancel", "label": "Cancel", "kind": "ghost" },
            { "key": "merge", "label": "Merge", "kind": "primary" }
        ]
        onAnswered: (answer) => {
            if (answer !== "merge")
                return
            dialog.workspace.renameArtist(dialog.artistKey, dialog.mergeName)
            dialog.close()
        }
    }

    contentItem: Column {
        spacing: 16

        Column {
            width: parent.width
            spacing: 4

            SectionLabel { text: "Edit artist" }
        }

        Column {
            width: parent.width
            spacing: 6

            SectionLabel { text: "Name" }

            TextField {
                id: nameField
                objectName: "artistEditName"
                width: parent.width
                height: 36
                color: Theme.textPrimary
                placeholderTextColor: Theme.textMuted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeBody
                selectByMouse: true
                background: Rectangle {
                    radius: Theme.radius
                    color: Theme.sidebar
                    border.color: nameField.activeFocus ? Theme.focus : Theme.separator
                }
                onAccepted: dialog.save()
            }
        }

        Column {
            width: parent.width
            spacing: 6

            SectionLabel { text: "Image" }

            Row {
                spacing: 16

                Item {
                    id: imageFrame
                    width: 80
                    height: 80

                    Rectangle {
                        anchors.fill: parent
                        radius: Theme.radius
                        color: Theme.surface
                    }

                    Image {
                        id: imagePicture
                        objectName: "artistEditImage"
                        anchors.fill: parent
                        visible: dialog.imagePreview.length > 0
                        source: dialog.imagePreview
                        fillMode: Image.PreserveAspectCrop
                        asynchronous: true
                        smooth: true
                        layer.enabled: true
                        layer.effect: MultiEffect {
                            maskEnabled: true
                            maskSource: imageMask
                        }
                    }

                    Item {
                        id: imageMask
                        anchors.fill: parent
                        visible: false
                        layer.enabled: true

                        Rectangle {
                            anchors.fill: parent
                            radius: Theme.radius
                        }
                    }

                    Icon {
                        anchors.centerIn: parent
                        visible: dialog.imagePreview.length === 0
                        name: "music"
                        size: 32
                        color: Theme.textMuted
                    }
                }

                Column {
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 8

                    TextButton {
                        objectName: "artistEditChooseImage"
                        text: "Choose…"
                        kind: "neutral"
                        onClicked: imageDialog.open()
                    }

                    TextButton {
                        objectName: "artistEditRemoveImage"
                        visible: dialog.imagePreview.length > 0
                        text: "Remove"
                        kind: "ghost"
                        onClicked: {
                            dialog.pendingImage = ""
                            dialog.pendingRemove = true
                        }
                    }
                }
            }
        }

        Column {
            width: parent.width
            spacing: 6

            SectionLabel { text: "Sources" }

            Column {
                width: parent.width
                spacing: 4

                Repeater {
                    model: dialog.linkItems

                    delegate: Row {
                        id: linkRow
                        required property var modelData
                        required property int index
                        width: parent ? parent.width : 0
                        height: 28
                        spacing: 10

                        Icon {
                            anchors.verticalCenter: parent.verticalCenter
                            name: linkRow.modelData.id === "website" || linkRow.modelData.id === "deezer"
                                ? "website" : "brand-" + linkRow.modelData.id
                            size: 16
                            color: Theme.textSecondary
                        }

                        Text {
                            anchors.verticalCenter: parent.verticalCenter
                            width: 96
                            text: linkRow.modelData.label
                            elide: Text.ElideRight
                            color: Theme.textPrimary
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontSizeSecondary
                        }

                        Text {
                            anchors.verticalCenter: parent.verticalCenter
                            width: parent.width - 16 - 96 - 24 - 3 * parent.spacing
                            text: linkRow.modelData.url
                            elide: Text.ElideMiddle
                            color: Theme.textMuted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontSizeSecondary
                        }

                        IconButton {
                            objectName: "artistEditRemoveLink_" + linkRow.index
                            anchors.verticalCenter: parent.verticalCenter
                            width: 24
                            height: 24
                            icon: "close"
                            iconSize: 14
                            tip: "Remove this link"
                            onClicked: dialog.removeLink(linkRow.index)
                        }
                    }
                }

                Text {
                    visible: dialog.linkItems.length === 0
                    text: "No sources yet."
                    color: Theme.textMuted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeSecondary
                }
            }

            Row {
                width: parent.width
                spacing: 8

                TextField {
                    id: linkField
                    objectName: "artistEditLinkField"
                    width: parent.width - addButton.width - parent.spacing
                    height: 36
                    color: Theme.textPrimary
                    placeholderTextColor: Theme.textMuted
                    placeholderText: "Add a link"
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeBody
                    selectByMouse: true
                    background: Rectangle {
                        radius: Theme.radius
                        color: Theme.sidebar
                        border.color: linkField.activeFocus ? Theme.focus : Theme.separator
                    }
                    onTextChanged: dialog.linkError = ""
                    onAccepted: dialog.addLink()
                }

                TextButton {
                    id: addButton
                    objectName: "artistEditAddLink"
                    anchors.verticalCenter: linkField.verticalCenter
                    text: "Add"
                    kind: "neutral"
                    onClicked: dialog.addLink()
                }
            }

            Text {
                objectName: "artistEditLinkError"
                visible: dialog.linkError.length > 0
                width: parent.width
                text: dialog.linkError
                wrapMode: Text.Wrap
                color: Theme.danger
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeSecondary
            }
        }

        Text {
            objectName: "artistEditError"
            visible: dialog.errorText.length > 0
            width: parent.width
            text: dialog.errorText
            wrapMode: Text.Wrap
            color: Theme.danger
            font.family: Theme.fontFamily
            font.pixelSize: Theme.fontSizeSecondary
        }

        Item {
            width: parent.width
            height: 32

            Row {
                anchors.right: parent.right
                spacing: 8

                TextButton {
                    objectName: "artistEditCancel"
                    text: "Cancel"
                    kind: "neutral"
                    onClicked: dialog.close()
                }

                TextButton {
                    objectName: "artistEditSave"
                    text: "Save"
                    kind: "primary"
                    onClicked: dialog.save()
                }
            }
        }
    }
}
