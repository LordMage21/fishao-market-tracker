pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: root
    // Qt boundary: QVariantList of {key,label,value,fallback,category,categoryLabel,spots} rows from Market.locationFactorRows.
    property var rows: []
    // Qt boundary: QVariantMap of localized strings (Market.words).
    property var words: ({})
    // Qt boundary: QVariantMap of location key -> app default multiplier.
    property var defaults: ({})
    // Qt boundary: JavaScript object holding the edited text for each location or spot.
    property var draftValues: ({})
    property string expandedParentKey: ""
    signal applied(var values)

    function chunkRows(items, cols) {
        var result = []
        for (var i = 0; i < items.length; i += cols) {
            var slice = []
            for (var j = 0; j < cols; j++)
                slice.push(i + j < items.length ? items[i + j] : null)
            result.push(slice)
        }
        return result
    }

    // Qt boundary: JavaScript array of {category, label, items, rows} section objects.
    readonly property var sections: {
        var result = []
        var byKey = {}
        if (!rows)
            return result
        for (var i = 0; i < rows.length; i++) {
            var row = rows[i]
            var cat = String(row.category || "")
            if (byKey[cat] === undefined) {
                byKey[cat] = result.length
                result.push({ category: cat, label: String(row.categoryLabel || cat), items: [], rows: [] })
            }
            result[byKey[cat]].items.push(row)
        }
        for (var s = 0; s < result.length; s++)
            result[s].rows = chunkRows(result[s].items, 2)
        return result
    }

    function format(value) {
        return Number(value).toString().replace(".", ",")
    }

    function valueFor(key) {
        for (var i = 0; i < rows.length; i++)
            if (rows[i].key === key)
                return rows[i].value
        return 1
    }

    function draftFor(key) {
        return draftValues[key] !== undefined ? draftValues[key] : format(valueFor(key))
    }

    function spotDraftFor(spot) {
        if (draftValues[spot.key] !== undefined)
            return draftValues[spot.key]
        return spot.inherited ? "" : format(spot.value)
    }

    function setValue(key, text) {
        var values = {}
        for (var existing in draftValues)
            values[existing] = draftValues[existing]
        values[key] = text
        draftValues = values
    }

    function defaultFor(key) {
        if (defaults && defaults[key] !== undefined)
            return defaults[key]
        for (var i = 0; i < rows.length; i++)
            if (rows[i].key === key)
                return rows[i].fallback
        return 1
    }

    function expandedRowIn(rowItems) {
        if (!rowItems || !expandedParentKey)
            return null
        for (var i = 0; i < rowItems.length; i++) {
            var item = rowItems[i]
            if (item && String(item.key) === expandedParentKey && item.spots && item.spots.length > 0)
                return item
        }
        return null
    }

    function resetAll() {
        var values = {}
        for (var i = 0; i < rows.length; i++) {
            values[rows[i].key] = format(defaultFor(rows[i].key))
            var spots = rows[i].spots
            if (spots) {
                for (var j = 0; j < spots.length; j++)
                    values[spots[j].key] = ""
            }
        }
        draftValues = values
    }

    function applyValues() {
        var result = {}
        for (var i = 0; i < rows.length; i++) {
            var key = rows[i].key
            var value = Number(String(draftFor(key)).replace(",", "."))
            if (!isFinite(value) || value <= 0) {
                errorLabel.visible = true
                return
            }
            result[key] = value
            var spots = rows[i].spots
            if (spots) {
                for (var j = 0; j < spots.length; j++) {
                    var spot = spots[j]
                    var rawText = String(spotDraftFor(spot)).trim()
                    if (rawText.length === 0) {
                        result[spot.key] = ""
                    } else {
                        var spotVal = Number(rawText.replace(",", "."))
                        if (!isFinite(spotVal) || spotVal <= 0) {
                            errorLabel.visible = true
                            return
                        }
                        result[spot.key] = spotVal
                    }
                }
            }
        }
        root.applied(result)
    }

    title: words.custom_location_factors || "Násobky lokací"
    modal: true
    width: Math.min(640, parent ? Math.max(360, parent.width - 32) : 640)
    height: Math.min(660, parent ? Math.max(340, parent.height - 48) : 660)
    anchors.centerIn: Overlay.overlay
    padding: 18

    onOpened: {
        errorLabel.visible = false
        draftValues = ({})
        expandedParentKey = ""
    }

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
            text: root.words.location_factors_note || ""
            color: Theme.muted
            font.pixelSize: 12
            wrapMode: Text.Wrap
        }

        Label {
            id: errorLabel
            objectName: "locationFactorsError"
            Layout.fillWidth: true
            visible: false
            text: root.words.location_factors_invalid || "Zadej kladné číslo u každé lokace."
            color: Theme.danger
            font.pixelSize: 12
            font.weight: Font.DemiBold
            wrapMode: Text.Wrap
        }

        Flickable {
            id: factorFlick
            objectName: "locationFactorList"
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            contentHeight: factorSections.implicitHeight
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar {}

            ColumnLayout {
                id: factorSections
                width: factorFlick.width - 10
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
                                objectName: "locationFactorSection_" + String(secBlock.modelData.category)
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
                                // Qt boundary: JS array of 2 row maps (or null placeholder).
                                required property var modelData
                                // Qt boundary: expanded parent row map in this specific row, or null.
                                readonly property var expandedRow: root.expandedRowIn(modelData)
                                Layout.fillWidth: true
                                spacing: 4

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 16

                                    Repeater {
                                        model: rowBlock.modelData
                                        delegate: Item {
                                            id: slotItem
                                            // Qt boundary: row map from Market.locationFactorRows or null spacer.
                                            required property var modelData
                                            readonly property bool hasItem: modelData !== null && modelData !== undefined
                                            readonly property bool hasSpots: hasItem && !!(modelData.spots && modelData.spots.length > 0)
                                            readonly property bool isExpanded: hasSpots && root.expandedParentKey === String(modelData.key)
                                            Layout.fillWidth: true
                                            Layout.preferredWidth: 1
                                            implicitHeight: 34

                                            RowLayout {
                                                visible: slotItem.hasItem
                                                anchors.fill: parent
                                                spacing: 6

                                                Label {
                                                    Layout.fillWidth: true
                                                    text: slotItem.hasItem ? String(slotItem.modelData.label) : ""
                                                    color: Theme.ink
                                                    font.pixelSize: 13
                                                    elide: Text.ElideRight
                                                }

                                                ToolButton {
                                                    objectName: slotItem.hasItem
                                                                ? "locationFactorExpand_" + String(slotItem.modelData.key) : ""
                                                    visible: slotItem.hasSpots
                                                    implicitWidth: 24
                                                    implicitHeight: 28
                                                    text: slotItem.isExpanded ? "▾" : "▸"
                                                    font.pixelSize: 11
                                                    onClicked: {
                                                        if (!slotItem.hasItem) return
                                                        var k = String(slotItem.modelData.key)
                                                        root.expandedParentKey = root.expandedParentKey === k ? "" : k
                                                    }
                                                    background: Rectangle {
                                                        radius: 6
                                                        color: slotItem.isExpanded ? Theme.mint
                                                             : (parent.hovered ? Theme.rowHover : "transparent")
                                                        border.width: slotItem.isExpanded ? 1 : 0
                                                        border.color: Theme.accent
                                                    }
                                                }

                                                TextField {
                                                    objectName: slotItem.hasItem
                                                                ? "locationFactor_" + String(slotItem.modelData.key) : ""
                                                    Layout.preferredWidth: 82
                                                    text: slotItem.hasItem ? root.draftFor(slotItem.modelData.key) : ""
                                                    validator: DoubleValidator { bottom: 0.000001; top: 1000000000 }
                                                    onTextEdited: if (slotItem.hasItem) root.setValue(slotItem.modelData.key, text)
                                                }
                                            }
                                        }
                                    }
                                }

                                // Inline sub-location multiplier overrides directly beneath the parent's row.
                                Rectangle {
                                    visible: rowBlock.expandedRow !== null
                                    Layout.fillWidth: true
                                    implicitHeight: spotFactorsCol.implicitHeight + 14
                                    radius: 6
                                    color: Theme.surface
                                    border.color: Theme.accent
                                    border.width: 1

                                    ColumnLayout {
                                        id: spotFactorsCol
                                        anchors.fill: parent
                                        anchors.margins: 7
                                        spacing: 6

                                        Label {
                                            text: rowBlock.expandedRow ? String(rowBlock.expandedRow.label) : ""
                                            color: Theme.ink
                                            font.pixelSize: 12
                                            font.weight: Font.DemiBold
                                        }

                                        GridLayout {
                                            Layout.fillWidth: true
                                            columns: 2
                                            columnSpacing: 16
                                            rowSpacing: 4

                                            Repeater {
                                                model: rowBlock.expandedRow ? rowBlock.expandedRow.spots : []
                                                delegate: RowLayout {
                                                    id: spotRow
                                                    // Qt boundary: spot row map inside parent.spots.
                                                    required property var modelData
                                                    Layout.fillWidth: true
                                                    spacing: 6
                                                    Label {
                                                        Layout.fillWidth: true
                                                        text: String(spotRow.modelData.label)
                                                        color: Theme.muted
                                                        font.pixelSize: 12
                                                        elide: Text.ElideRight
                                                    }
                                                    TextField {
                                                        objectName: "locationFactor_" + String(spotRow.modelData.key)
                                                        Layout.preferredWidth: 82
                                                        placeholderText: rowBlock.expandedRow
                                                            ? root.draftFor(rowBlock.expandedRow.key) : ""
                                                        text: root.spotDraftFor(spotRow.modelData)
                                                        validator: DoubleValidator { bottom: 0.000001; top: 1000000000 }
                                                        onTextEdited: root.setValue(spotRow.modelData.key, text)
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
                objectName: "locationFactorsReset"
                text: root.words.reset_default || "Obnovit výchozí"
                onClicked: {
                    errorLabel.visible = false
                    root.resetAll()
                }
            }
            Item { Layout.fillWidth: true }
            ActionButton {
                objectName: "locationFactorsCancel"
                text: root.words.cancel || "Zrušit"
                onClicked: root.close()
            }
            ActionButton {
                objectName: "locationFactorsApply"
                text: root.words.save || "Uložit"
                primary: true
                onClicked: root.applyValues()
            }
        }
    }
}
