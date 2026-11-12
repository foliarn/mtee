import QtQuick
import QtQuick.Controls.Basic
import Mtee

// The layout of a settings page (plan 138.1), shared by Settings and the plugin pages: an optional
// heading, optional content above the tabs (headerContent), a strip of tabs, then a scrolling column
// of groups and rows, 720 px wide at most. The children declared in the layout are the pages. Each
// page shows itself while its own visibility matches currentKey. The parent keeps the chosen key
// (Settings keeps it per centre window) and answers pageChosen.
Item {
    id: layout

    // The heading, as in the Settings tab. Empty hides it.
    property string title: ""
    // The tabs, in order: {key, label, enabled}. A tab with enabled false is drawn muted and ignores
    // clicks. The strip is hidden when there is one tab or none.
    property var pages: []
    property string currentKey: ""
    property int bottomInset: 0
    // The width of the column that the pages and their rows fill.
    readonly property real columnWidth: Math.min(720, layout.width - 48)

    // Content above the tabs, for example the header of a plugin page.
    property alias headerContent: headerColumn.data
    // The pages. They go below the tabs, in the column.
    default property alias pageContent: column.data

    signal pageChosen(string key)

    // Each change of page starts at the top of the page.
    onCurrentKeyChanged: flick.contentY = 0

    Flickable {
        id: flick
        WheelScrollHandler { flickable: flick }
        anchors.fill: parent
        contentHeight: column.implicitHeight + 48 + layout.bottomInset
        clip: true
        // The page scrolls by the wheel and the scroll bar only: a drag on the page does not move it.
        interactive: false
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ThinScrollBar {}

        Column {
            id: column
            x: 24
            width: layout.columnWidth
            spacing: 8

            // The gap above the first line: this spacer and the column spacing make 12 px.
            Item { width: 1; height: 4 }

            Text {
                visible: layout.title.length > 0
                text: layout.title
                color: Theme.textPrimary
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSizeHeading
                font.weight: Font.Bold
            }

            // The header slot. Empty, it is hidden, so it takes no room and no spacing.
            Item {
                id: headerSlot
                width: column.width
                height: headerColumn.height
                visible: height > 0

                Column {
                    id: headerColumn
                    width: parent.width
                    spacing: 8
                }
            }

            // The tabs. The strip scrolls sideways when the window is narrow.
            Flickable {
                id: tabFlick
                objectName: "settingsTabs"
                visible: layout.pages.length > 1
                // The tabs may not fit the 720 px column: the strip takes the page width.
                width: layout.width - 48
                height: Theme.tabHeight
                contentWidth: tabRow.width
                contentHeight: Theme.tabHeight
                flickableDirection: Flickable.HorizontalFlick
                clip: true
                boundsBehavior: Flickable.StopAtBounds

                Row {
                    id: tabRow
                    height: Theme.tabHeight

                    Repeater {
                        model: layout.pages

                        delegate: Item {
                            id: tabItem
                            required property var modelData
                            required property int index
                            readonly property bool current: layout.currentKey === modelData.key
                            readonly property bool offered: modelData.enabled !== false

                            objectName: "settingsTab_" + modelData.key
                            width: tabLabel.implicitWidth + 24
                            height: Theme.tabHeight

                            Text {
                                id: tabLabel
                                anchors.verticalCenter: parent.verticalCenter
                                // The first tab starts on the heading left edge; the others keep a 12 px gap.
                                x: tabItem.index === 0 ? 0 : 12
                                text: tabItem.modelData.label.toUpperCase()
                                color: !tabItem.offered ? Theme.textMuted
                                    : tabItem.current || tabMouse.containsMouse ? Theme.textPrimary
                                    : Theme.textSecondary
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.fontSizeCaption
                                font.weight: Font.DemiBold
                                font.letterSpacing: 1.1
                            }

                            Rectangle {
                                visible: tabItem.current
                                anchors.bottom: parent.bottom
                                // Under the label itself: the first label has no 12 px inset.
                                x: tabLabel.x
                                width: tabLabel.implicitWidth
                                height: 2
                                color: Theme.primary
                            }

                            MouseArea {
                                id: tabMouse
                                anchors.fill: parent
                                enabled: tabItem.offered
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: layout.pageChosen(tabItem.modelData.key)
                            }
                        }
                    }
                }
            }
        }
    }
}
