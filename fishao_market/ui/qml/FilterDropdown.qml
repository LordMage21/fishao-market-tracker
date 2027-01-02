pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window

Item {
    id: root
    // Qt boundary: QVariantList of {key, label, optional category/categoryLabel/spots} maps supplied by Market.
    property var options: []
    // Qt boundary: QVariantList of selected key strings supplied by Catalog.
    property var selectedKeys: []
    property string allLabel: "All"
    property string clearLabel: "Clear"
    property string selectedCountTemplate: "Selected: {count}"
    property string accessibleLabel: ""
    property string optionPrefix: "filterOption"
    property string controlPrefix: "filterDropdown"
    property string zoneGuideLabel: "Mapa zón"
    property int columns: 3
    property int popupWidth: 580
    property bool controlEnabled: true
    property string expandedParentKey: ""
    readonly property bool popupOpen: dropdownPopup.visible
    readonly property bool hasSelection: selectedKeys && selectedKeys.length > 0
    readonly property string displayText: summaryText()
    readonly property string tooltipText: fullSelectionText()
    readonly property bool hasCategories: computeHasCategories()
    // Qt boundary: JavaScript array of {category, label, items, rows} section objects.
    readonly property var sections: buildSections()

    signal toggled(string key)
    signal cleared()
    signal zoneGuideRequested(string section)

    implicitWidth: 190
    implicitHeight: 34

    function closePopup() {
        if (dropdownPopup.visible)
            dropdownPopup.close()
    }

    function openPopup() {
        if (root.controlEnabled && !dropdownPopup.visible)
            dropdownPopup.open()
    }

    function togglePopup() {
        if (!root.controlEnabled)
            return
        if (dropdownPopup.visible)
            dropdownPopup.close()
        else
            dropdownPopup.open()
    }

    function computeHasCategories() {
        if (!options)
            return false
        for (var i = 0; i < options.length; i++) {
            if (options[i].category && String(options[i].category).length > 0)
                return true
        }
        return false
    }

    function chunkRows(items, cols) {
        var step = Math.max(1, cols)
        var rows = []
        for (var i = 0; i < items.length; i += step) {
            var slice = []
            for (var j = 0; j < step; j++)
                slice.push(i + j < items.length ? items[i + j] : null)
            rows.push(slice)
        }
        return rows
    }

    function buildSections() {
        if (!options || options.length === 0)
            return []
        if (!hasCategories)
            return [{ category: "", label: "", items: options, rows: chunkRows(options, columns) }]
        var result = []
        var byKey = {}
        for (var i = 0; i < options.length; i++) {
            var opt = options[i]
            var cat = String(opt.category || "")
            if (byKey[cat] === undefined) {
                byKey[cat] = result.length
                result.push({ category: cat, label: String(opt.categoryLabel || cat), items: [], rows: [] })
            }
            result[byKey[cat]].items.push(opt)
        }
        for (var s = 0; s < result.length; s++)
            result[s].rows = chunkRows(result[s].items, columns)
        return result
    }

    function findSpotLabel(key) {
        if (!options)
            return ""
        var needle = String(key)
        for (var i = 0; i < options.length; i++) {
            var spots = options[i].spots
            if (!spots)
                continue
            for (var j = 0; j < spots.length; j++) {
                if (String(spots[j].key) === needle) {
                    var shortName = spots[j].mapGroup === "palm_island"
                        ? String(spots[j].code) : String(spots[j].label)
                    return String(options[i].label) + " (" + shortName + ")"
                }
            }
        }
        return ""
    }

    function labelFor(key) {
        var needle = String(key)
        if (options) {
            for (var i = 0; i < options.length; i++) {
                if (String(options[i].key) === needle)
                    return String(options[i].label)
            }
            var spotLabel = findSpotLabel(needle)
            if (spotLabel.length > 0)
                return spotLabel
        }
        return needle
    }

    function isSelected(key) {
        if (!selectedKeys)
            return false
        var needle = String(key)
        for (var i = 0; i < selectedKeys.length; i++) {
            if (String(selectedKeys[i]) === needle)
                return true
        }
        return false
    }

    function spotSelectionState(opt) {
        if (!opt || !opt.spots || opt.spots.length === 0 || !selectedKeys || selectedKeys.length === 0)
            return "none"
        var count = 0
        for (var i = 0; i < opt.spots.length; i++) {
            if (isSelected(opt.spots[i].key))
                count++
        }
        if (count === 0)
            return "none"
        return count === opt.spots.length ? "all" : "partial"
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

    function isPalmSpots(opt) {
        return opt && opt.spots && opt.spots.length > 0
            && String(opt.spots[0].mapGroup || "") === "palm_island"
    }

    function summaryText() {
        if (!selectedKeys || selectedKeys.length === 0)
            return allLabel
        var first = labelFor(selectedKeys[0])
        if (selectedKeys.length === 1)
            return first
        return first + " +" + String(selectedKeys.length - 1)
    }

    function fullSelectionText() {
        if (!selectedKeys || selectedKeys.length === 0)
            return ""
        var names = []
        for (var i = 0; i < selectedKeys.length; i++)
            names.push(labelFor(selectedKeys[i]))
        return names.join(", ")
    }

    Rectangle {
        id: triggerFrame
        anchors.fill: parent
        radius: 7
        color: dropdownPopup.visible ? Theme.paper
             : (root.hasSelection ? Theme.mint
                : (triggerHover.hovered && root.controlEnabled ? Theme.buttonHover : Theme.surface))
        border.width: (dropdownPopup.visible || triggerBtn.visualFocus) ? 2 : 1
        border.color: (dropdownPopup.visible || triggerBtn.visualFocus || root.hasSelection)
                      ? Theme.accent
                      : (triggerHover.hovered && root.controlEnabled ? Theme.accent : Theme.line)
        opacity: root.controlEnabled ? 1.0 : 0.55

        HoverHandler { id: triggerHover }
        ToolTip.visible: triggerHover.hovered && root.tooltipText.length > 0 && !dropdownPopup.visible
        ToolTip.delay: 350
        ToolTip.text: root.tooltipText

        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 10
            anchors.rightMargin: 6
            spacing: 4

            AbstractButton {
                id: triggerBtn
                objectName: root.controlPrefix + "Button"
                Layout.fillWidth: true
                Layout.fillHeight: true
                enabled: root.controlEnabled
                focusPolicy: Qt.StrongFocus
                Accessible.role: Accessible.ComboBox
                Accessible.name: (root.accessibleLabel || root.allLabel) + ": " + root.displayText
                onClicked: root.togglePopup()
                contentItem: Label {
                    objectName: root.controlPrefix + "Label"
                    text: root.displayText
                    color: root.hasSelection ? Theme.ink : Theme.muted
                    font.pixelSize: 13
                    font.weight: root.hasSelection ? Font.DemiBold : Font.Normal
                    verticalAlignment: Text.AlignVCenter
                    elide: Text.ElideRight
                }
                MouseArea {
                    anchors.fill: parent
                    acceptedButtons: Qt.NoButton
                    cursorShape: root.controlEnabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                }
            }

            AbstractButton {
                id: clearBtn
                objectName: root.controlPrefix + "Clear"
                visible: root.hasSelection
                enabled: root.controlEnabled
                implicitWidth: 20
                implicitHeight: 20
                focusPolicy: Qt.NoFocus
                Accessible.name: root.clearLabel
                onClicked: root.cleared()
                background: Rectangle {
                    radius: 6
                    color: clearHover.hovered ? Theme.rowHover : "transparent"
                    HoverHandler { id: clearHover }
                }
                contentItem: Text {
                    text: "×"
                    color: Theme.muted
                    font.pixelSize: 14
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                }
                MouseArea {
                    anchors.fill: parent
                    acceptedButtons: Qt.NoButton
                    cursorShape: Qt.PointingHandCursor
                }
            }

            Text {
                text: dropdownPopup.visible ? "▴" : "▾"
                color: dropdownPopup.visible || root.hasSelection ? Theme.accent : Theme.muted
                font.pixelSize: 11
                Layout.rightMargin: 2
            }
        }
    }

    Popup {
        id: dropdownPopup
        objectName: root.controlPrefix + "Popup"
        parent: root
        x: Math.min(0, root.Window.window ? (root.Window.window.width - root.mapToItem(null, 0, 0).x - width - 20) : 0)
        y: root.height + 4
        width: Math.min(
            root.popupWidth,
            root.Window.window ? Math.max(260, root.Window.window.width - 40) : root.popupWidth
        )
        height: Math.min(
            480,
            root.Window.window ? Math.max(220, root.Window.window.height - 170) : 480,
            popupColumn.implicitHeight + 20
        )
        modal: false
        dim: false
        focus: true
        padding: 10
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent

        background: Rectangle {
            color: Theme.paper
            border.color: Theme.line
            border.width: 1
            radius: 8
        }

        contentItem: ColumnLayout {
            id: popupColumn
            spacing: 6

            RowLayout {
                Layout.fillWidth: true
                spacing: 8

                AbstractButton {
                    id: allOptionBtn
                    objectName: root.controlPrefix + "AllOption"
                    Layout.fillWidth: true
                    implicitHeight: 30
                    hoverEnabled: true
                    onClicked: root.cleared()
                    background: Rectangle {
                        radius: 6
                        color: !root.hasSelection ? Theme.mint
                             : (allOptionBtn.hovered ? Theme.rowHover : "transparent")
                    }
                    contentItem: RowLayout {
                        spacing: 6
                        Item {
                            Layout.preferredWidth: 16
                            Layout.preferredHeight: 16
                            Text {
                                anchors.centerIn: parent
                                visible: !root.hasSelection
                                text: "✓"
                                color: Theme.accent
                                font.pixelSize: 13
                                font.bold: true
                            }
                        }
                        Label {
                            Layout.fillWidth: true
                            text: root.allLabel
                            color: Theme.ink
                            font.pixelSize: 13
                            font.weight: !root.hasSelection ? Font.DemiBold : Font.Normal
                            elide: Text.ElideRight
                        }
                    }
                    MouseArea {
                        anchors.fill: parent
                        acceptedButtons: Qt.NoButton
                        cursorShape: Qt.PointingHandCursor
                    }
                }

                Label {
                    visible: root.hasSelection
                    text: root.selectedCountTemplate.replace(
                        "{count}", String(root.selectedKeys ? root.selectedKeys.length : 0)
                    )
                    color: Theme.muted
                    font.pixelSize: 12
                    Layout.rightMargin: 4
                }
            }

            Rectangle {
                Layout.fillWidth: true
                implicitHeight: 1
                color: Theme.line
            }

            Flickable {
                id: sectionsFlick
                Layout.fillWidth: true
                Layout.fillHeight: true
                implicitHeight: sectionsColumn.implicitHeight
                clip: true
                contentHeight: sectionsColumn.implicitHeight
                boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

                ColumnLayout {
                    id: sectionsColumn
                    width: sectionsFlick.width
                    spacing: 8

                    Repeater {
                        id: sectionRepeater
                        model: root.sections
                        delegate: ColumnLayout {
                            id: sectionBlock
                            // Qt boundary: JS section object {category, label, items, rows} from buildSections().
                            required property var modelData
                            required property int index
                            Layout.fillWidth: true
                            spacing: 4

                            RowLayout {
                                visible: sectionBlock.modelData.label.length > 0
                                Layout.fillWidth: true
                                Layout.topMargin: sectionBlock.index > 0 ? 4 : 0
                                spacing: 8
                                Label {
                                    objectName: root.controlPrefix + "Section_" + String(sectionBlock.modelData.category)
                                    text: String(sectionBlock.modelData.label).toUpperCase()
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
                                model: sectionBlock.modelData.rows
                                delegate: ColumnLayout {
                                    id: rowBlock
                                    // Qt boundary: JS array of up to `columns` option maps (or null placeholders).
                                    required property var modelData
                                    // Qt boundary: expanded parent option inside this specific row, or null.
                                    readonly property var expandedOption: root.expandedOptionInRow(modelData, root.expandedParentKey)
                                    Layout.fillWidth: true
                                    spacing: 4

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 6

                                        Repeater {
                                            model: rowBlock.modelData
                                            delegate: Item {
                                                id: optionCell
                                                // Qt boundary: delegate modelData - option map or null spacer.
                                                required property var modelData
                                                readonly property bool hasItem: modelData !== null && modelData !== undefined
                                                readonly property bool chosen: hasItem && root.isSelected(modelData.key)
                                                readonly property bool hasSpots: hasItem && !!(modelData.spots && modelData.spots.length > 0)
                                                readonly property string spotState: hasSpots ? root.spotSelectionState(modelData) : "none"
                                                readonly property bool isExpanded: hasSpots && root.expandedParentKey === String(modelData.key)
                                                Layout.fillWidth: true
                                                Layout.preferredWidth: 1
                                                implicitHeight: 30

                                                Rectangle {
                                                    visible: optionCell.hasItem
                                                    anchors.fill: parent
                                                    radius: 6
                                                    color: optionCell.chosen ? Theme.mint
                                                         : (optionCell.spotState !== "none" ? Theme.badgeAltBg
                                                            : (optionBtn.hovered || expandBtn.hovered ? Theme.rowHover : "transparent"))
                                                    border.width: optionCell.isExpanded ? 1 : 0
                                                    border.color: Theme.accent
                                                }

                                                RowLayout {
                                                    visible: optionCell.hasItem
                                                    anchors.fill: parent
                                                    spacing: 0

                                                    AbstractButton {
                                                        id: optionBtn
                                                        objectName: optionCell.hasItem
                                                                    ? root.optionPrefix + "_" + String(optionCell.modelData.key) : ""
                                                        Layout.fillWidth: true
                                                        Layout.fillHeight: true
                                                        hoverEnabled: true
                                                        Accessible.role: Accessible.CheckBox
                                                        Accessible.checked: optionCell.chosen
                                                        Accessible.name: optionCell.hasItem ? String(optionCell.modelData.label) : ""
                                                        onClicked: if (optionCell.hasItem) root.toggled(String(optionCell.modelData.key))
                                                        contentItem: RowLayout {
                                                            spacing: 5
                                                            Item {
                                                                Layout.preferredWidth: 16
                                                                Layout.preferredHeight: 16
                                                                Text {
                                                                    anchors.centerIn: parent
                                                                    visible: optionCell.chosen || optionCell.spotState !== "none"
                                                                    text: optionCell.chosen ? "✓"
                                                                        : (optionCell.spotState === "all" ? "✓" : "—")
                                                                    color: Theme.accent
                                                                    font.pixelSize: 13
                                                                    font.bold: true
                                                                }
                                                            }
                                                            Label {
                                                                Layout.fillWidth: true
                                                                text: optionCell.hasItem ? String(optionCell.modelData.label) : ""
                                                                color: Theme.ink
                                                                font.pixelSize: 13
                                                                font.weight: (optionCell.chosen || optionCell.spotState !== "none")
                                                                             ? Font.DemiBold : Font.Normal
                                                                elide: Text.ElideRight
                                                            }
                                                        }
                                                        MouseArea {
                                                            anchors.fill: parent
                                                            acceptedButtons: Qt.NoButton
                                                            cursorShape: Qt.PointingHandCursor
                                                        }
                                                    }

                                                    AbstractButton {
                                                        id: expandBtn
                                                        objectName: optionCell.hasItem
                                                                    ? root.optionPrefix + "Expand_" + String(optionCell.modelData.key) : ""
                                                        visible: optionCell.hasSpots
                                                        Layout.preferredWidth: 26
                                                        Layout.fillHeight: true
                                                        hoverEnabled: true
                                                        Accessible.name: optionCell.hasItem ? String(optionCell.modelData.label) + " spots" : ""
                                                        onClicked: {
                                                            if (!optionCell.hasItem) return
                                                            var k = String(optionCell.modelData.key)
                                                            root.expandedParentKey = root.expandedParentKey === k ? "" : k
                                                        }
                                                        contentItem: Text {
                                                            text: optionCell.isExpanded ? "▾" : "▸"
                                                            color: optionCell.isExpanded || optionCell.spotState !== "none"
                                                                   ? Theme.accent : Theme.muted
                                                            font.pixelSize: 11
                                                            horizontalAlignment: Text.AlignHCenter
                                                            verticalAlignment: Text.AlignVCenter
                                                        }
                                                        MouseArea {
                                                            anchors.fill: parent
                                                            acceptedButtons: Qt.NoButton
                                                            cursorShape: Qt.PointingHandCursor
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
                                        implicitHeight: spotPanelCol.implicitHeight + 14
                                        radius: 6
                                        color: Theme.surface
                                        border.color: Theme.accent
                                        border.width: 1

                                        ColumnLayout {
                                            id: spotPanelCol
                                            anchors.fill: parent
                                            anchors.margins: 7
                                            spacing: 6

                                            RowLayout {
                                                Layout.fillWidth: true
                                                spacing: 6
                                                Label {
                                                    Layout.fillWidth: true
                                                    text: rowBlock.expandedOption
                                                          ? String(rowBlock.expandedOption.label) : ""
                                                    color: Theme.ink
                                                    font.pixelSize: 12
                                                    font.weight: Font.DemiBold
                                                    elide: Text.ElideRight
                                                }
                                                AbstractButton {
                                                    objectName: root.controlPrefix + "ZoneGuideButton"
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
                                                        text: "? " + root.zoneGuideLabel
                                                        color: Theme.accent
                                                        font.pixelSize: 11
                                                        font.weight: Font.DemiBold
                                                        verticalAlignment: Text.AlignVCenter
                                                    }
                                                }
                                            }

                                            Flow {
                                                Layout.fillWidth: true
                                                spacing: 5
                                                Repeater {
                                                    model: rowBlock.expandedOption
                                                           ? rowBlock.expandedOption.spots : []
                                                    delegate: AbstractButton {
                                                        id: spotChip
                                                        // Qt boundary: spot map {key, code, label, hint, mapGroup}.
                                                        required property var modelData
                                                        readonly property bool spotChosen: root.isSelected(modelData.key)
                                                        readonly property bool isPalm: String(modelData.mapGroup || "") === "palm_island"
                                                        objectName: root.optionPrefix + "_" + String(modelData.key)
                                                        implicitHeight: 28
                                                        implicitWidth: isPalm ? 36 : Math.max(84, spotLabelText.implicitWidth + 20)
                                                        hoverEnabled: true
                                                        Accessible.role: Accessible.CheckBox
                                                        Accessible.checked: spotChosen
                                                        Accessible.name: String(modelData.label)
                                                        ToolTip.visible: spotChip.hovered && String(modelData.hint || "").length > 0
                                                        ToolTip.delay: 250
                                                        ToolTip.text: String(modelData.label) + ": " + String(modelData.hint || "")
                                                        onClicked: root.toggled(String(modelData.key))
                                                        background: Rectangle {
                                                            radius: 6
                                                            color: spotChip.spotChosen ? Theme.mint
                                                                 : (spotChip.hovered ? Theme.rowHover : Theme.paper)
                                                            border.color: spotChip.spotChosen ? Theme.accent : Theme.line
                                                            border.width: 1
                                                        }
                                                        contentItem: Label {
                                                            id: spotLabelText
                                                            text: spotChip.isPalm
                                                                  ? String(spotChip.modelData.code)
                                                                  : String(spotChip.modelData.label)
                                                            color: spotChip.spotChosen ? Theme.ink : Theme.muted
                                                            font.pixelSize: 12
                                                            font.weight: spotChip.spotChosen ? Font.DemiBold : Font.Normal
                                                            horizontalAlignment: Text.AlignHCenter
                                                            verticalAlignment: Text.AlignVCenter
                                                        }
                                                        MouseArea {
                                                            anchors.fill: parent
                                                            acceptedButtons: Qt.NoButton
                                                            cursorShape: Qt.PointingHandCursor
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
        }
    }
}
