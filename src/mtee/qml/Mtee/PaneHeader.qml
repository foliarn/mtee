import QtQuick

// Title row of a sidebar pane, as in VS Code: uppercase caption and actions. With titleClickable
// the title is a button (plan 139.4): a rounded hover highlight like a nav row, a pointing hand,
// and titleClicked() on a click. Other panes keep the plain caption.
Item {
    id: header

    property string title: ""
    property bool titleClickable: false
    default property alias actions: actionRow.data

    signal titleClicked()

    implicitHeight: 36

    Rectangle {
        id: titleHighlight
        anchors.left: parent.left
        anchors.leftMargin: 10
        anchors.verticalCenter: parent.verticalCenter
        width: titleText.implicitWidth + 12
        height: titleText.implicitHeight + 6
        radius: Theme.radius
        color: header.titleClickable && titleArea.containsMouse ? Theme.surface : "transparent"
    }

    Text {
        id: titleText
        anchors.left: parent.left
        anchors.leftMargin: 16
        anchors.verticalCenter: parent.verticalCenter
        text: header.title.toUpperCase()
        color: header.titleClickable && titleArea.containsMouse ? Theme.textPrimary : Theme.textSecondary
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSizeCaption
        font.weight: Font.DemiBold
        font.letterSpacing: 1.1
    }

    MouseArea {
        id: titleArea
        objectName: header.titleClickable ? "paneHeaderTitle" : ""
        anchors.fill: titleHighlight
        visible: header.titleClickable
        enabled: header.titleClickable
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: header.titleClicked()
    }

    Row {
        id: actionRow
        anchors.right: parent.right
        anchors.rightMargin: 6
        anchors.verticalCenter: parent.verticalCenter
        spacing: 2
    }
}
