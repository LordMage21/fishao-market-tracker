pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: root
    // Qt boundary: QVariantList of {key, label, optional category/categoryLabel/spots} maps supplied by Market.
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
    property string expandedParentKey: ""
    signal applied(var keys)
    signal zoneGuideRequested(string section)

    // Qt boundary: JavaScript array of {key, label, optional category/categoryLabel/spots} objects merged for the grid.
    readonly property var mergedOptions: {
        var result = []
        var seen = {}
        if (options) {
            for (var i = 0; i < options.length; i++) {
                var option = options[i]
                var optKey = String(option.key)
                if (!seen[optKey]) {
                    seen[optKey] = true
                    result.push(option)
                }
                if (option.spots) {
                    for (var s = 0; s < option.spots.length; s++)
                        seen[String(option.spots[s].key)] = true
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
    readonly property bool hasCategories: {
        for (var i = 0; i < mergedOptions.length; i++) {
            if (mergedOptions[i].category && String(mergedOptions[i].category).length > 0)
                return true
        }
        return false
    }
    // Qt boundary: JavaScript array of {category, label, items, rows} section objects.
    readonly property var sections: {
        if (mergedOptions.length === 0)
            return []
        if (!hasCategories)
            return [{ category: "", label: "", items: mergedOptions, rows: chunkRows(mergedOptions, 2) }]
        var result = []
        var byKey = {}
        for (var i = 0; i < mergedOptions.length; i++) {
            var opt = mergedOptions[i]
            var cat = String(opt.category || "")
            if (byKey[cat] === undefined) {
                byKey[cat] = result.length
                result.push({ category: cat, label: String(opt.categoryLabel || cat), items: [], rows: [] })
            }
            result[byKey[cat]].items.push(opt)
        }
        for (var s = 0; s < result.length; s++)
            result[s].rows = chunkRows(result[s].items, 2)
        return result
    }
    readonly property bool allChecked: {
        if (mergedOptions.length === 0)
            return false
        for (var i = 0; i < mergedOptions.length; i++) {
            if (checkedMap[String(mergedOptions[i].key)] !== true)
                return false
        }
        return true
    }
    readonly property string toggleLabel: allChecked
        ? (words.exception_baits_clear_all || "Odznačit vše")
        : (words.exception_baits_select_all || "Označit vše")

    function chunkRows(items, cols) {
        var rows = []
        for (var i = 0; i < items.length; i += cols) {
            var slice = []
            for (var j = 0; j < cols; j++)
                slice.push(i + j < items.length ? items[i + j] : null)
            rows.push(slice)
        }
        return rows
    }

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

    function expandedOptionInRow(rowItems, key) {
        if (!rowItems || !key)
            return null
        for (var i = 0; i < rowItems.length; i++) {
            var item = rowItems[i]
            if (item && String(item.key) === key && item.spots && item.spots.length > 0)
                return item
        }
        return null
    }

    function hasCheckedSpot(opt) {
        if (!opt || !opt.spots)
            return false
        for (var i = 0; i < opt.spots.length; i++) {
            if (checkedMap[String(opt.spots[i].key)] === true)
                return true
        }
        return false
    }

    function isPalmSpots(opt) {
        return opt && opt.spots && opt.spots.length > 0
            && String(opt.spots[0].mapGroup || "") === "palm_island"
    }

    function openFor(keys) {
        expandedParentKey = ""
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
            map[String(key)] = true
        else
            delete map[String(key)]
        checkedMap = map
    }

    function toggleItemChecked(key) {
        var needle = String(key)
        setItemChecked(needle, checkedMap[needle] !== true)
    }

    function toggleAll() {
        var map = {}
        if (!allChecked) {
            for (var i = 0; i < mergedOptions.length; i++)
                map[String(mergedOptions[i].key)] = true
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
        for (var existing in checkedMap) {
            if (checkedMap[existing] === true && !seen[existing]) {
                seen[existing] = true
                result.push(existing)
            }
        }
        return result
    }

    title: root.titleText || words.exception_baits_title || "Vybrat návnady"
    modal: true
    width: Math.min(620, parent ? Math.max(360, parent.width - 32) : 620)
    height: Math.min(
        parent ? Math.max(340, parent.height - 48) : 560,
        Math.max(360, 175 + pickerSections.implicitHeight)
    )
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

        Flickable {
            id: pickerFlick
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            contentHeight: pickerSections.implicitHeight
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

            ColumnLayout {
                id: pickerSections
                width: pickerFlick.width - 8
                spacing: 8

                Repeater {
                    model: root.sections
                    delegate: ColumnLayout {
                        id: secBlock
                        // Qt boundary: JS section object {category, label, items, rows}.
                        required property var modelData
                        required property int index
                        Layout.fillWidth: true
                        spacing: 4

                        RowLayout {
                            visible: secBlock.modelData.label.length > 0
                            Layout.fillWidth: true
                            Layout.topMargin: secBlock.index > 0 ? 6 : 0
                            spacing: 8
                            Label {
                                objectName: root.dialogPrefix + "Section_" + String(secBlock.modelData.category)
                                text: String(secBlock.modelData.label).toUpperCase()
                                color: Theme.muted
                                font.pixelSize: 10
                                font.bold: true
                                font.letterSpacing: 0.9
                            }
                            Rectangle {
                                Layout.fillWidth: true
                                implicitHeight: 1
                                color: Theme.line
                            }
                        }

                        Repeater {
                            model: secBlock.modelData.rows
                            delegate: ColumnLayout {
                                id: rowBlock
                                // Qt boundary: JS array of 2 option maps (or null placeholder).
                                required property var modelData
                                // Qt boundary: expanded parent option inside this specific row, or null.
                                readonly property var expandedOption: root.expandedOptionInRow(modelData, root.expandedParentKey)
                                Layout.fillWidth: true
                                spacing: 4

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 14

                                    Repeater {
                                        model: rowBlock.modelData
                                        delegate: Item {
                                            id: optSlot
                                            // Qt boundary: delegate modelData - option map or null spacer.
                                            required property var modelData
                                            readonly property bool hasItem: modelData !== null && modelData !== undefined
                                            readonly property bool hasSpots: hasItem && !!(modelData.spots && modelData.spots.length > 0)
                                            readonly property bool spotActive: hasSpots && root.hasCheckedSpot(modelData)
                                            readonly property bool isExpanded: hasSpots && root.expandedParentKey === String(modelData.key)
                                            Layout.fillWidth: true
                                            Layout.preferredWidth: 1
                                            implicitHeight: 32

                                            RowLayout {
                                                visible: optSlot.hasItem
                                                anchors.fill: parent
                                                spacing: 2

                                                CheckBox {
                                                    objectName: optSlot.hasItem
                                                                ? root.optionPrefix + "_" + String(optSlot.modelData.key) : ""
                                                    Layout.fillWidth: true
                                                    text: optSlot.hasItem ? String(optSlot.modelData.label) : ""
                                                    font.pixelSize: 13
                                                    checked: optSlot.hasItem && root.checkedMap[String(optSlot.modelData.key)] === true
                                                    onToggled: if (optSlot.hasItem) root.setItemChecked(String(optSlot.modelData.key), checked)
                                                }

                                                ToolButton {
                                                    objectName: optSlot.hasItem
                                                                ? root.optionPrefix + "Expand_" + String(optSlot.modelData.key) : ""
                                                    visible: optSlot.hasSpots
                                                    implicitWidth: 26
                                                    implicitHeight: 26
                                                    text: optSlot.isExpanded ? "▾" : "▸"
                                                    font.pixelSize: 11
                                                    onClicked: {
                                                        if (!optSlot.hasItem) return
                                                        var k = String(optSlot.modelData.key)
                                                        root.expandedParentKey = root.expandedParentKey === k ? "" : k
                                                    }
                                                    background: Rectangle {
                                                        radius: 6
                                                        color: optSlot.isExpanded || optSlot.spotActive
                                                               ? Theme.mint : (parent.hovered ? Theme.rowHover : "transparent")
                                                        border.width: optSlot.isExpanded ? 1 : 0
                                                        border.color: Theme.accent
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }

                                // Inline sub-location panel directly beneath the expanded parent's row.
                                Rectangle {
                                    visible: rowBlock.expandedOption !== null
                                    Layout.fillWidth: true
                                    implicitHeight: spotBox.implicitHeight + 14
                                    radius: 6
                                    color: Theme.surface
                                    border.color: Theme.accent
                                    border.width: 1

                                    ColumnLayout {
                                        id: spotBox
                                        anchors.fill: parent
                                        anchors.margins: 7
                                        spacing: 6

                                        RowLayout {
                                            Layout.fillWidth: true
                                            Label {
                                                Layout.fillWidth: true
                                                text: rowBlock.expandedOption ? String(rowBlock.expandedOption.label) : ""
                                                color: Theme.ink
                                                font.pixelSize: 12
                                                font.weight: Font.DemiBold
                                            }
                                            AbstractButton {
                                                objectName: root.dialogPrefix + "ZoneGuideButton"
                                                visible: root.isPalmSpots(rowBlock.expandedOption)
                                                implicitHeight: 24
                                                leftPadding: 8; rightPadding: 8
                                                hoverEnabled: true
                                                onClicked: root.zoneGuideRequested("palm_island")
                                                background: Rectangle {
                                                    radius: 6
                                                    color: parent.hovered ? Theme.mint : Theme.paper
                                                    border.color: Theme.line
                                                    border.width: 1
                                                }
                                                contentItem: Label {
                                                    text: "? " + (root.words.zone_guide_button || "Mapa zón")
                                                    color: Theme.accent
                                                    font.pixelSize: 11
                                                    font.weight: Font.DemiBold
                                                }
                                            }
                                        }

                                        Flow {
                                            Layout.fillWidth: true
                                            spacing: 5
                                            Repeater {
                                                model: rowBlock.expandedOption ? rowBlock.expandedOption.spots : []
                                                delegate: AbstractButton {
                                                    id: spotBtn
                                                    // Qt boundary: spot map {key, code, label, hint, mapGroup}.
                                                    required property var modelData
                                                    readonly property bool chosen: root.checkedMap[String(modelData.key)] === true
                                                    readonly property bool isPalm: String(modelData.mapGroup || "") === "palm_island"
                                                    objectName: root.optionPrefix + "_" + String(modelData.key)
                                                    implicitHeight: 28
                                                    implicitWidth: isPalm ? 36 : Math.max(88, spotBtnLabel.implicitWidth + 20)
                                                    hoverEnabled: true
                                                    ToolTip.visible: spotBtn.hovered && String(modelData.hint || "").length > 0
                                                    ToolTip.delay: 250
                                                    ToolTip.text: String(modelData.label) + ": " + String(modelData.hint || "")
                                                    onClicked: root.setItemChecked(String(modelData.key), !spotBtn.chosen)
                                                    background: Rectangle {
                                                        radius: 6
                                                        color: spotBtn.chosen ? Theme.mint
                                                             : (spotBtn.hovered ? Theme.rowHover : Theme.paper)
                                                        border.color: spotBtn.chosen ? Theme.accent : Theme.line
                                                        border.width: 1
                                                    }
                                                    contentItem: Label {
                                                        id: spotBtnLabel
                                                        text: spotBtn.isPalm ? String(spotBtn.modelData.code) : String(spotBtn.modelData.label)
                                                        color: spotBtn.chosen ? Theme.ink : Theme.muted
                                                        font.pixelSize: 12
                                                        font.weight: spotBtn.chosen ? Font.DemiBold : Font.Normal
                                                        horizontalAlignment: Text.AlignHCenter
                                                        verticalAlignment: Text.AlignVCenter
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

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
