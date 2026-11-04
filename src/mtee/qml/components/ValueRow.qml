import QtQuick
import Mtee

// A settings row that shows a value which cannot be changed here, such as a version (moved from
// SettingsView, 138.1). Fills the width of its parent column.
Item {
    id: valueRow

    property string label: ""
    property string value: ""

    width: parent ? parent.width : 0
    height: 44

    Text {
        anchors.verticalCenter: parent.verticalCenter
        text: valueRow.label
        color: Theme.textPrimary
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSizeBody
    }

    Text {
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        text: valueRow.value
        color: Theme.textSecondary
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSizeSecondary
    }
}
