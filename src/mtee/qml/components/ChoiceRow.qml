import QtQuick
import QtQuick.Controls.Basic
import Mtee

// A settings row: a label and a description, with a choice of buttons on the right. The button of
// the current value is primary. Fills the width of its parent column (moved from SettingsView, 138.1).
Item {
    id: choiceRow

    property string label: ""
    property string description: ""
    property var options: []
    property var current: ""
    signal chosen(var value)

    width: parent ? parent.width : 0
    height: Math.max(52, choiceTexts.implicitHeight + 16)

    Column {
        id: choiceTexts
        anchors.left: parent.left
        anchors.right: choices.left
        anchors.rightMargin: 24
        anchors.verticalCenter: parent.verticalCenter
        spacing: 2

        Text {
            text: choiceRow.label
            color: Theme.textPrimary
            font.family: Theme.fontFamily
            font.pixelSize: Theme.fontSizeBody
        }

        Text {
            width: parent.width
            text: choiceRow.description
            wrapMode: Text.WordWrap
            color: Theme.textSecondary
            font.family: Theme.fontFamily
            font.pixelSize: Theme.fontSizeSmall
        }
    }

    Row {
        id: choices
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        spacing: 4

        Repeater {
            model: choiceRow.options

            delegate: TextButton {
                required property var modelData
                objectName: "choice_" + modelData.value
                implicitHeight: 28
                text: modelData.label
                kind: choiceRow.current === modelData.value ? "primary" : "ghost"
                onClicked: choiceRow.chosen(modelData.value)
            }
        }
    }
}
