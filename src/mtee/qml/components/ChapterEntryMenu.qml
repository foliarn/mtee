import QtQuick
import "ChapterActions.js" as ChapterActions
import Mtee

// The right-click menu of one tracklist entry (plan 148, C3), shared by the row tracklist and the
// fullscreen card. ``recordingId`` is the recording whose tracklist holds the entry, not the entry's
// own track. A linked entry (naming a library track) opens the usual TrackMenu of that track, the
// entry's plugin actions as its first group. An unlinked entry opens an ActionMenu of its plugin
// actions alone, and opens nothing when no action is offered.
Item {
    id: entryMenu

    required property var workspace
    // The objectNames of the two menus, so that each caller's tests find its own.
    property string trackMenuName: "chapterContextMenu"
    property string actionMenuName: "chapterActionMenu"

    visible: false

    function open(anchorItem, recordingId, entry, entryIndex, x, y) {
        const linkedId = String(entry.trackId || "")
        const row = linkedId.length > 0 ? workspace.track(linkedId) : null
        if (row && row.id !== undefined) {
            trackMenu.trackId = linkedId
            trackMenu.trackIds = [linkedId]
            trackMenu.orderedIds = [linkedId]
            trackMenu.folderId = row.folder || ""
            trackMenu.chapterContext = { "recordingId": recordingId, "index": entryIndex, "entry": entry }
            trackMenu.extraGroups = ChapterActions.actionGroup(workspace.pluginUi, recordingId, entry)
            trackMenu.captureQueueTargets()
            trackMenu.prepare(true)
            trackMenu.popup(anchorItem, x, y)
            return
        }
        const groups = ChapterActions.actionGroup(workspace.pluginUi, recordingId, entry)
        if (groups.length === 0)
            return
        actionMenu.chapterContext = { "recordingId": recordingId, "index": entryIndex, "entry": entry }
        actionMenu.groups = groups
        actionMenu.popup(anchorItem, x, y)
    }

    TrackMenu {
        id: trackMenu
        objectName: entryMenu.trackMenuName
        workspace: entryMenu.workspace
        source: ""
    }

    ActionMenu {
        id: actionMenu
        objectName: entryMenu.actionMenuName
        property var chapterContext: ({})
        onTriggered: (actionId) => {
            if (actionId.indexOf("chapter:") !== 0)
                return
            entryMenu.workspace.pluginUi.runChapterAction(actionId.substring(8),
                chapterContext.recordingId, chapterContext.index, chapterContext.entry)
            actionMenu.close()
        }
    }
}
