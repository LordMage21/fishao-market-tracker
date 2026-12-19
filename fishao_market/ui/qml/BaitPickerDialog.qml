pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: root
    // Qt boundary: QVariantList of {key, label} maps supplied by Market.baitOptions.
    property var options: []
    // Qt boundary: QVariantMap of localized strings (Market.words).
    property var words: ({})
    // defaultKeys is bound to a list<string> and draftKeys is only assigned
    // from keyList(); both keep length/index iteration semantics in JS.
    property list<string> defaultKeys: []
    property list<string> draftKeys: []
    // Qt boundary: JavaScript object used as a string -> bool lookup for checkboxes.
    property var checkedMap: ({})
    // Optional labels so the same dialog can pick baits or locations.
    property string titleText: ""
    property string noteText: ""
    property string resetText: ""
    property string applyText: ""
    property string optionPrefix: "baitOption"
    property string dialogPrefix: "baitPicker"
    signal applied(var keys)

    // Qt boundary: JavaScript array of {key, label} objects merged for the grid.
    readonly property var mergedOptions: {
        var result = []
        var seen = {}
        if (options) {
            for (var i = 0; i < options.length; i++) {
                var option = options[i]
                if (!seen[option.key]) {
                    seen[option.key] = true
                    result.push(option)
                }
            }
        }
        for (var j = 0; j < draftKeys.length; j++) {
            var key = draftKeys[j]
            if (!seen[key]) {
                seen[key] = true
                result.push({ key: key, label: fallbackLabel(key) })
            }
        }
        return result
    }
    readonly property bool allChecked: {
        if (mergedOptions.length === 0)
            return false
        for (var i = 0; i < mergedOptions.length; i++) {
            if (checkedMap[mergedOptions[i].key] !== true)
                return false
        }
        return true
    }
    readonly property string toggleLabel: allChecked
        ? (words.exception_baits_clear_all || "Odznačit vše")
        : (words.exception_baits_select_all || "Označit vše")

    function fallbackLabel(key) {
        var parts = String(key).replace(/_/g, " ").split(" ")
        for (var i = 0; i < parts.length; i++) {
            if (parts[i].length > 0)
                parts[i] = parts[i].charAt(0).toUpperCase() + parts[i].slice(1).toLowerCase()
        }
        return parts.join(" ")
    }

    function keyList(value) {
        if (value === undefined || value === null)
            return []
        var source = typeof value === "string" ? value.split(",") : value
        var result = []
        for (var i = 0; i < source.length; i++) {
            var key = String(source[i]).trim()
            if (key.length > 0 && result.indexOf(key) < 0)
                result.push(key)
        }
        return result
    }

    function openFor(keys) {
        draftKeys = keyList(keys)
        var map = {}
        for (var i = 0; i < draftKeys.length; i++)
            map[draftKeys[i]] = true
        checkedMap = map
        open()
    }

    function setItemChecked(key, value) {
        var map = {}
        for (var existing in checkedMap) {
            if (checkedMap[existing] === true)
                map[existing] = true
        }
        if (value)
            map[key] = true
        else
            delete map[key]
        checkedMap = map
    }

    function toggleAll() {
        var map = {}
        if (!allChecked) {
            for (var i = 0; i < mergedOptions.length; i++)
                map[mergedOptions[i].key] = true
        }
        checkedMap = map
    }

    function resetSelection() {
        draftKeys = keyList(defaultKeys)
        var map = {}
        for (var i = 0; i < draftKeys.length; i++)
            map[draftKeys[i]] = true
        checkedMap = map
    }

    function selectedKeys() {
        var result = []
        var seen = {}
        for (var i = 0; i < draftKeys.length; i++) {
            var key = draftKeys[i]
            if (checkedMap[key] === true && !seen[key]) {
                seen[key] = true
                result.push(key)
            }
        }
        for (var j = 0; j < mergedOptions.length; j++) {
            var optionKey = mergedOptions[j].key
            if (checkedMap[optionKey] === true && !seen[optionKey]) {
                seen[optionKey] = true
                result.push(optionKey)
            }
        }
        return result
    }

    title: root.titleText || words.exception_baits_title || "Vybrat návnady"
    modal: true
    width: Math.min(560, parent ? Math.max(340, parent.width - 32) : 560)
    height: Math.min(540, 160 + Math.ceil(mergedOptions.length / 2) * 36)
    anchors.centerIn: Overlay.overlay
    padding: 18

    background: Rectangle {
        color: Theme.paper
        border.color: Theme.line
        radius: 10
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 10

        Label {
            Layout.fillWidth: true
            text: root.noteText || root.words.exception_baits_note
                  || "Zaškrtni všechny návnady, které má ryba v této výjimce."
            color: Theme.muted
            font.pixelSize: 12
            wrapMode: Text.Wrap
        }

        GridLayout {
            Layout.fillWidth: true
            columns: 2
            columnSpacing: 18
            rowSpacing: 0
            Repeater {
                model: root.mergedOptions
                delegate: CheckBox {
                    // Qt boundary: delegate modelData - JavaScript {key, label} object from mergedOptions.
                    required property var modelData
                    objectName: root.optionPrefix + "_" + modelData.key
                    Layout.fillWidth: true
                    text: modelData.label
                    font.pixelSize: 13
                    checked: root.checkedMap[modelData.key] === true
                    onToggled: root.setItemChecked(modelData.key, checked)
                }
            }
        }

        Item { Layout.fillHeight: true }

        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            ActionButton {
                objectName: root.dialogPrefix + "Reset"
                text: root.resetText || root.words.exception_reset || "Obnovit"
                onClicked: root.resetSelection()
            }
            ActionButton {
                objectName: root.dialogPrefix + "ToggleAll"
                text: root.toggleLabel
                onClicked: root.toggleAll()
            }
            Item { Layout.fillWidth: true }
            ActionButton {
                objectName: root.dialogPrefix + "Cancel"
                text: root.words.cancel || "Zrušit"
                onClicked: root.close()
            }
            ActionButton {
                objectName: root.dialogPrefix + "Apply"
                text: root.applyText || root.words.exception_baits_apply || "Použít"
                primary: true
                onClicked: {
                    root.applied(root.selectedKeys())
                    root.close()
                }
            }
        }
    }
}
