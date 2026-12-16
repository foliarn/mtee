.pragma library

// The plugin actions of one tracklist entry (plan 148, C3), as one menu group. Ids are prefixed
// "chapter:" so the menus can tell them from their own items. Empty when no action is offered,
// or when the build has no plugin service.
function actionGroup(pluginUi, recordingId, entry) {
    if (!pluginUi || typeof pluginUi.chapterActions !== "function")
        return []
    const actions = pluginUi.chapterActions(recordingId, entry) || []
    if (actions.length === 0)
        return []
    return [{
        "id": "chapter",
        "items": actions.map(action => ({
            "id": "chapter:" + action.id,
            "label": action.label,
            "objectName": "chapterAction_" + action.id
        }))
    }]
}
