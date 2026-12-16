import QtQuick
import QtQuick.Dialogs
import Mtee

// The native save dialog that a plugin asks for (plan 149, C8). The window opens it on
// ``pluginUi.saveFileRequested(request, title, name, filters, folderUrl)``; the answer goes back on
// ``pluginUi.saveFileChosen(request, url)``, with "" for a cancel. The platform dialog asks before it
// overwrites a file. The host keeps only the request identifier while the dialog is open.
Item {
    id: host

    required property var workspace
    readonly property var ui: workspace.pluginUi
    property string request: ""

    objectName: "pluginSaveDialogHost"

    Connections {
        target: host.ui
        function onSaveFileRequested(id, title, name, filters, folderUrl) {
            host.request = id
            saveDialog.title = title
            saveDialog.nameFilters = filters
            saveDialog.currentFolder = folderUrl
            // The suggested name is the file of the folder, so the platform dialog shows it.
            saveDialog.currentFile = folderUrl.replace(/\/+$/, "") + "/" + encodeURIComponent(name)
            saveDialog.open()
        }
    }

    FileDialog {
        id: saveDialog
        objectName: "pluginSaveFileDialog"
        fileMode: FileDialog.SaveFile
        onAccepted: host.ui.saveFileChosen(host.request, String(selectedFile))
        onRejected: host.ui.saveFileChosen(host.request, "")
    }
}
