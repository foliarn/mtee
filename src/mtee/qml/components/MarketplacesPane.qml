import QtQuick
import QtQuick.Controls.Basic
import Mtee

// The Marketplaces tab (plan 138.3), opened from the Plugins view: the plugin lists the Plugins
// view reads (workspace.pluginsView). A list can be added, switched off and removed; the official
// list can only be switched off. It is a settings page, with one tab and the same layout as Settings.
SettingsLayout {
    id: page

    required property var workspace
    readonly property var view: workspace.pluginsView ? workspace.pluginsView : null

    objectName: "marketplacesPane"
    title: "Marketplaces"
    pages: [{ "key": "marketplaces", "label": "Marketplaces" }]
    currentKey: "marketplaces"

    Column {
        id: marketplacesPage
        objectName: "marketplacesSettings"
        width: page.columnWidth
        spacing: 8

        function addCurrent() {
            if (page.view && page.view.addMarketplace(addInput.text) === true)
                addInput.text = ""
        }

        Text {
            width: parent.width
            topPadding: 8
            wrapMode: Text.WordWrap
            text: "Where the Plugins view finds plugins to install. Add a GitHub repository (owner/repo) or the https address of an index.json. Plugins from lists other than the official one are not reviewed by MTEE: add only lists you trust."
            color: Theme.textSecondary
            font.family: Theme.fontFamily
            font.pixelSize: Theme.fontSizeSmall
        }

        Repeater {
            model: page.view ? page.view.marketplaces : []

            delegate: Item {
                id: listRow
                required property var modelData
                required property int index
                width: marketplacesPage.width
                height: 52

                Column {
                    anchors.left: parent.left
                    anchors.right: listRemove.visible ? listRemove.left : listSwitch.left
                    anchors.rightMargin: 24
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 2

                    Row {
                        spacing: 8

                        Text {
                            text: listRow.modelData.title
                            elide: Text.ElideRight
                            color: Theme.textPrimary
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontSizeBody
                        }

                        Text {
                            objectName: "marketplaceOfficial_" + listRow.index
                            visible: listRow.modelData.official === true
                            anchors.verticalCenter: parent.verticalCenter
                            text: "Official"
                            color: Theme.textMuted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontSizeCaption
                        }
                    }

                    Text {
                        width: parent.width
                        visible: text.length > 0
                        text: listRow.modelData.stateText || ""
                        elide: Text.ElideRight
                        color: Theme.textSecondary
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeSmall
                    }
                }

                TextButton {
                    id: listRemove
                    objectName: "removeMarketplace_" + listRow.index
                    visible: listRow.modelData.official !== true
                    anchors.right: listSwitch.left
                    anchors.rightMargin: 16
                    anchors.verticalCenter: parent.verticalCenter
                    implicitHeight: 28
                    kind: "ghost"
                    text: "Remove"
                    onClicked: if (page.view) page.view.removeMarketplace(listRow.modelData.address)
                }

                ToggleSwitch {
                    id: listSwitch
                    objectName: "marketplaceSwitch_" + listRow.index
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    checked: listRow.modelData.enabled === true
                    onToggled: (on) => { if (page.view) page.view.setMarketplaceEnabled(listRow.modelData.address, on) }
                }

                Rectangle {
                    anchors.bottom: parent.bottom
                    width: parent.width
                    height: 1
                    color: Theme.separator
                }
            }
        }

        Item { width: parent.width; height: 16 }

        Item {
            width: parent.width
            height: 32

            Rectangle {
                id: addBox
                anchors.left: parent.left
                anchors.right: addButton.left
                anchors.rightMargin: 8
                anchors.verticalCenter: parent.verticalCenter
                height: 32
                color: addInput.activeFocus ? Theme.editor : Theme.chrome
                border.width: 1
                border.color: addInput.activeFocus ? Theme.focus : Theme.separator

                TextInput {
                    id: addInput
                    objectName: "marketplaceAddress"
                    anchors.left: parent.left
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
                    readOnly: page.view === null
                    onTextEdited: if (page.view) page.view.clearMarketplaceAddError()
                    Keys.onReturnPressed: marketplacesPage.addCurrent()
                    Keys.onEnterPressed: marketplacesPage.addCurrent()

                    Text {
                        anchors.verticalCenter: parent.verticalCenter
                        visible: addInput.text.length === 0
                        text: "owner/repo or https://…/index.json"
                        color: Theme.textMuted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSizeSecondary
                    }
                }
            }

            TextButton {
                id: addButton
                objectName: "addMarketplace"
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                implicitHeight: 32
                kind: "neutral"
                text: "Add"
                enabledAction: page.view !== null
                onClicked: marketplacesPage.addCurrent()
            }
        }

        Text {
            objectName: "marketplaceAddError"
            width: parent.width
            topPadding: 8
            visible: text.length > 0
            wrapMode: Text.WordWrap
            text: (page.view && page.view.marketplaceAddError) || ""
            color: Theme.danger
            font.family: Theme.fontFamily
            font.pixelSize: Theme.fontSizeSmall
        }
    }
}
