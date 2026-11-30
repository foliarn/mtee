import QtQuick
import QtQuick.Controls.Basic
import Mtee

// The detail tab of a plugin (tab kind "plugin", ref = plugin id or Marketplace key "id@address"),
// on the layout of Settings (plan 138.5). One header says the whole state: name, author, version,
// one status word, the switch and the one action. The tabs are About, then one tab per Settings
// page of the plugin while it runs. The row comes from workspace.pluginsView.detail(id) and is read
// again at each change of the view. Nothing here touches a file: the switch, the actions and the
// removal are slots.
Rectangle {
    id: detail

    required property var workspace
    property var tab
    property int groupIndex: 0
    property int bottomInset: 0
    readonly property var pluginsView: workspace.pluginsView
    readonly property var pluginUi: workspace.pluginUi || null
    readonly property string pluginId: tab ? String(tab.ref) : ""
    // The row of the plugin: an installed plugin, or a Marketplace entry that is not installed.
    property var row: ({})
    // The Marketplace entry of the plugin (the row itself when it is not installed).
    property var offer: ({})
    readonly property bool installed: row.status !== undefined
    readonly property bool missing: pluginId.length > 0 && Object.keys(row).length === 0
    readonly property bool updateAvailable: installed && !!row.updateVersion
    readonly property string actionText: updateAvailable ? "Update to " + row.updateVersion
        : offer.state === "install" ? "Install"
        : offer.state === "update" ? "Update to " + offer.version : ""
    readonly property string statusWord: missing ? "Uninstalled"
        : !installed ? "Not installed" : (row.statusText || "")
    // The colours of the Plugins list: Running in the accent, Failed in the warning colour.
    readonly property color statusColor: row.status === "running" ? Theme.primary
        : row.status === "failed" ? Theme.warning : Theme.textMuted
    // The facts line of About: only the facts known for the plugin.
    readonly property string factsText: {
        const parts = []
        if (row.version) parts.push("Version " + row.version)
        if (row.licence) parts.push("Licence " + row.licence)
        if (installed) {
            if (row.installedFrom === "marketplace")
                parts.push("From " + (offer.sourceTitle || "the plugin list"))
            else
                parts.push("From a plugin file")
        }
        if (installed && row.librariesCount > 0)
            parts.push("Bundled libraries: " + row.librariesCount)
        return parts.join(" · ")
    }
    // The tabs: About, then the Settings pages of the running plugin (pluginPages).
    property var tabList: [{ "key": "about", "label": "About" }]
    property var pluginPages: []
    // The tab shown. It is kept while this plugin tab is open; it is not saved.
    property string page: "about"

    objectName: "pluginDetail"
    color: Theme.editor

    function refresh() {
        const view = detail.pluginsView
        const found = view && detail.pluginId.length > 0 ? view.detail(detail.pluginId) : ({})
        let entry = found
        if (found.status !== undefined && view) {
            // An installed plugin's offer is the Marketplace entry named by its offerKey.
            const listed = view.marketplace.find(item => item.key === found.offerKey)
            entry = listed === undefined ? ({}) : listed
        }
        detail.row = found
        detail.offer = entry
        // A page the plugin asked for with open_plugin_page is shown once; otherwise About stays.
        const wanted = detail.pluginUi && detail.pluginId.length > 0
            ? detail.pluginUi.takePageRequest(detail.pluginId) : ""
        if (wanted.length > 0)
            detail.page = wanted
        detail.refreshTabs()
    }

    // The tabs follow the Settings pages of the running plugin. A list that is the same as before is
    // not set again, so an open page keeps its state when the views report the same plugin again.
    function refreshTabs() {
        const running = detail.installed && detail.row.status === "running" && detail.pluginUi
        const own = running ? detail.pluginUi.settingsPagesFor(detail.row.id) : []
        if (JSON.stringify(own) !== JSON.stringify(detail.pluginPages))
            detail.pluginPages = own
        const next = [{ "key": "about", "label": "About" }].concat(own)
        if (JSON.stringify(next) !== JSON.stringify(detail.tabList))
            detail.tabList = next
        if (detail.page !== "about" && !own.some(item => item.key === detail.page))
            detail.page = "about"
    }

    function runAction() {
        const view = detail.pluginsView
        if (!view)
            return
        if (detail.updateAvailable || detail.offer.state === "update") {
            const key = detail.installed && detail.row.offerKey ? detail.row.offerKey : detail.pluginId
            view.update(key)
        } else if (detail.offer.state === "install") {
            view.install(detail.offer.key || detail.pluginId)
        }
    }

    Component.onCompleted: refresh()
    onPluginIdChanged: {
        detail.page = "about"
        refresh()
    }

    Connections {
        target: detail.pluginsView
        ignoreUnknownSignals: true
        function onChanged() { detail.refresh() }
    }

    Connections {
        target: detail.pluginUi
        ignoreUnknownSignals: true
        function onChanged() { detail.refresh() }
        function onPageRequested(pluginId) { if (pluginId === detail.pluginId) detail.refresh() }
    }

    SettingsLayout {
        id: layout

        anchors.fill: parent
        bottomInset: detail.bottomInset
        pages: detail.tabList
        currentKey: detail.page
        onPageChosen: (key) => detail.page = key

        // The header: the one place for the state of the plugin. The tile, the name and the byline
        // share a row; the switch and the action sit at its right, centred on that block. The restart
        // and error lines come below, aligned with the name.
        headerContent: [
            Column {
                id: header
                objectName: "pluginHeader"
                width: parent.width
                spacing: 6

                Row {
                    id: topRow
                    width: parent.width
                    spacing: 16

                    PluginLetterTile {
                        id: tile
                        tileSize: 48
                        letter: detail.row.letter || detail.offer.letter || ""
                    }

                    Column {
                        id: headerText
                        width: topRow.width - tile.width - actions.width - topRow.spacing * 2
                        spacing: 4

                        Text {
                            objectName: "pluginDetailTitle"
                            width: parent.width
                            wrapMode: Text.WordWrap
                            text: detail.row.title || (detail.tab ? detail.tab.title : "")
                            color: Theme.textPrimary
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontSizeTitle
                            font.weight: Font.Bold
                        }

                        Row {
                            spacing: 6

                            Text {
                                objectName: "pluginDetailByline"
                                visible: text.length > 0
                                text: [detail.row.author, detail.row.version,
                                    !detail.installed && !detail.missing && detail.row.sourceTitle
                                        ? "From " + detail.row.sourceTitle : ""]
                                    .filter(part => !!part).join(" · ")
                                color: Theme.textSecondary
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.fontSizeSecondary
                            }

                            Text {
                                objectName: "pluginStatusWord"
                                visible: text.length > 0
                                text: detail.statusWord
                                color: detail.statusColor
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.fontSizeSecondary
                            }
                        }
                    }

                    // The switch and the action, centred on the tile and the name block.
                    Item {
                        id: actions
                        width: actionsColumn.width
                        height: Math.max(tile.height, headerText.height)

                        Column {
                            id: actionsColumn
                            anchors.verticalCenter: parent.verticalCenter
                            spacing: 8

                            // The one action: an install, or an update. Nothing when the plugin is up to date.
                            TextButton {
                                objectName: "pluginAction"
                                visible: detail.actionText.length > 0
                                text: detail.actionText
                                kind: "primary"
                                onClicked: detail.runAction()
                            }

                            // The switch only for an installed plugin; the change applies after a restart.
                            ToggleSwitch {
                                objectName: "pluginSwitch"
                                visible: detail.installed
                                checked: detail.row.enabled === true
                                onToggled: (on) => { if (detail.pluginsView) detail.pluginsView.setEnabled(detail.row.id, on) }
                            }
                        }
                    }
                }

                Text {
                    objectName: "pluginRestart"
                    visible: text.length > 0
                    x: tile.width + topRow.spacing
                    width: header.width - x
                    wrapMode: Text.WordWrap
                    text: detail.missing ? "Restart MTEE to finish."
                        : detail.installed && detail.row.status === "restart" ? "Restart MTEE to apply."
                        : ""
                    color: Theme.textSecondary
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeSmall
                }

                Text {
                    objectName: "pluginError"
                    visible: detail.row.status === "failed" && (detail.row.error || "").length > 0
                    x: tile.width + topRow.spacing
                    width: header.width - x
                    wrapMode: Text.WordWrap
                    text: detail.row.error || ""
                    color: Theme.warning
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeSmall
                }
            }
        ]

        // About: the description, the README as blocks, the facts and Uninstall.
        Column {
            objectName: "pluginAbout"
            width: layout.columnWidth
            visible: detail.page === "about"
            spacing: 8

            Text {
                objectName: "pluginDescription"
                width: parent.width
                topPadding: 4
                visible: text.length > 0
                text: detail.row.description || ""
                wrapMode: Text.WordWrap
                color: Theme.textPrimary
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeBody
            }

            Group {
                title: "README"
                visible: readme.count > 0
            }

            // The README drawn by MTEE (readme_blocks.py): headings, paragraphs, lists, code and rules.
            // Each block is a Loader that shows the component of its kind; the block is set on load.
            Column {
                id: readme
                objectName: "pluginReadme"
                width: parent.width
                visible: count > 0
                readonly property int count: (detail.row.readmeBlocks || []).length

                Repeater {
                    model: detail.row.readmeBlocks || []

                    delegate: Loader {
                        id: blockLoader
                        required property var modelData
                        width: readme.width
                        sourceComponent: modelData.kind === "heading" ? headingBlock
                            : modelData.kind === "bullet" ? bulletBlock
                            : modelData.kind === "code" ? codeBlock
                            : modelData.kind === "rule" ? ruleBlock
                            : paragraphBlock
                        onLoaded: item.block = modelData
                    }
                }
            }

            Rectangle {
                width: parent.width
                height: 1
                color: Theme.separator
            }

            Text {
                objectName: "pluginFacts"
                width: parent.width
                visible: text.length > 0
                wrapMode: Text.WordWrap
                text: detail.factsText
                color: Theme.textMuted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeSmall
            }

            Text {
                objectName: "pluginOffHint"
                width: parent.width
                visible: detail.installed && detail.row.enabled !== true
                wrapMode: Text.WordWrap
                text: "Turn the plugin on to see its settings."
                color: Theme.textSecondary
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeSmall
            }

            // Uninstall has no confirmation: the folder goes to the Recycle Bin, the data stays.
            Item {
                width: parent.width
                height: uninstall.height + 16 + 8
                visible: detail.installed

                Text {
                    width: parent.width
                    topPadding: 8
                    wrapMode: Text.WordWrap
                    text: "The plugin goes to the Recycle Bin. Its data stays."
                    color: Theme.textMuted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeSmall
                }

                DangerButton {
                    id: uninstall
                    objectName: "pluginUninstall"
                    anchors.right: parent.right
                    anchors.bottom: parent.bottom
                    text: "Uninstall"
                    onClicked: { if (detail.pluginsView) detail.pluginsView.uninstall(detail.row.id) }
                }
            }
        }

        // The Settings pages of the running plugin: a QML file of the plugin, loaded by URL. Each one
        // is a tab; it is loaded only while its tab is shown.
        Repeater {
            model: detail.pluginPages

            delegate: Loader {
                id: pageLoader
                required property var modelData
                objectName: "pluginPage_" + modelData.key
                width: layout.columnWidth
                visible: detail.page === modelData.key
                active: visible
                source: detail.pluginUi ? detail.pluginUi.settingsPageQml(modelData.key) : ""
                onLoaded: {
                    item.workspace = detail.workspace
                    item.backend = detail.pluginUi.settingsPageBackend(modelData.key)
                }
                // A page that does not load says so, instead of an empty tab.
                onStatusChanged: if (status === Loader.Error) sourceComponent = pageFailed
            }
        }
    }

    Component {
        id: pageFailed

        Text {
            width: parent ? parent.width : 0
            topPadding: 8
            wrapMode: Text.WordWrap
            text: "This page could not be loaded."
            color: Theme.warning
            font.family: Theme.fontFamily
            font.pixelSize: Theme.fontSizeSecondary
        }
    }

    // The README blocks (plan 138, feedback round 1). Only http and https links open; a README
    // holds no image and no HTML. Nothing is selectable: the text is only read.
    Component {
        id: headingBlock

        Text {
            id: heading
            property var block: ({})
            width: parent ? parent.width : 0
            topPadding: 14
            bottomPadding: 2
            text: heading.block.text || ""
            textFormat: Text.StyledText
            wrapMode: Text.WordWrap
            color: Theme.textPrimary
            font.family: Theme.fontFamily
            font.pixelSize: heading.block.level <= 2 ? Theme.fontSizeTitle : Theme.fontSizeBody
            font.weight: Font.DemiBold
        }
    }

    Component {
        id: paragraphBlock

        Text {
            id: paragraph
            property var block: ({})
            width: parent ? parent.width : 0
            topPadding: 8
            text: paragraph.block.text || ""
            textFormat: Text.StyledText
            linkColor: Theme.primary
            wrapMode: Text.Wrap
            lineHeightMode: Text.ProportionalHeight
            lineHeight: 1.25
            color: Theme.textPrimary
            font.family: Theme.fontFamily
            font.pixelSize: Theme.fontSizeBody
            onLinkActivated: (link) => {
                if (link.startsWith("https://") || link.startsWith("http://"))
                    Qt.openUrlExternally(link)
            }

            MouseArea {
                anchors.fill: parent
                acceptedButtons: Qt.NoButton
                hoverEnabled: true
                cursorShape: paragraph.hoveredLink.length > 0 ? Qt.PointingHandCursor : Qt.ArrowCursor
            }
        }
    }

    // A list item: the marker in the secondary colour, then the text. The text starts 16 px after
    // the marker, so wrapped lines align with the text, not with the marker.
    Component {
        id: bulletBlock

        Item {
            id: bullet
            property var block: ({})
            readonly property real indent: 16 + 16 * bullet.block.level
            width: parent ? parent.width : 0
            implicitHeight: body.implicitHeight
            height: implicitHeight

            Text {
                x: bullet.indent
                y: body.topPadding
                text: bullet.block.marker || "•"
                color: Theme.textSecondary
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeBody
            }

            Text {
                id: body
                x: bullet.indent + 20
                width: bullet.width - x
                topPadding: 4
                text: bullet.block.text || ""
                textFormat: Text.StyledText
                linkColor: Theme.primary
                wrapMode: Text.Wrap
                lineHeightMode: Text.ProportionalHeight
                lineHeight: 1.25
                color: Theme.textPrimary
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeBody
                onLinkActivated: (link) => {
                    if (link.startsWith("https://") || link.startsWith("http://"))
                        Qt.openUrlExternally(link)
                }

                MouseArea {
                    anchors.fill: parent
                    acceptedButtons: Qt.NoButton
                    hoverEnabled: true
                    cursorShape: body.hoveredLink.length > 0 ? Qt.PointingHandCursor : Qt.ArrowCursor
                }
            }
        }
    }

    // A code block: the theme's chrome colour, a plain monospace text that wraps.
    Component {
        id: codeBlock

        Item {
            id: code
            property var block: ({})
            width: parent ? parent.width : 0
            height: box.height + 16

            Rectangle {
                id: box
                y: 8
                width: parent.width
                height: codeText.implicitHeight + 20
                radius: Theme.radiusControl
                color: Theme.chrome

                Text {
                    id: codeText
                    x: 10
                    y: 10
                    width: box.width - 20
                    text: code.block.text || ""
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    color: Theme.textSecondary
                    font.family: "Consolas"
                    font.pixelSize: Theme.fontSizeSmall
                }
            }
        }
    }

    Component {
        id: ruleBlock

        Item {
            property var block: ({})
            width: parent ? parent.width : 0
            height: 17

            Rectangle {
                y: 8
                width: parent.width
                height: 1
                color: Theme.separator
            }
        }
    }
}
