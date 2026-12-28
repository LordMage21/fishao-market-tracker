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
    // Qt boundary: QVariantMap of bait key -> multiplier from the saved config.
    property var factors: ({})
    // Qt boundary: QVariantMap of default bait multipliers.
    property var defaults: ({})
    // Qt boundary: JavaScript object holding the edited text for each bait.
    property var draftValues: ({})
    property bool autoSync: true
    signal autoSyncToggled(bool enabled)
    signal applied(var values)

    // Qt boundary: JavaScript array of {key, label} rows for the repeater.
    readonly property var mergedOptions: {
        var result = []
        var seen = {}
        if (options) {
            for (var i = 0; i < options.length; i++)
                addOption(result, seen, options[i].key, options[i].label)
        }
        addMapKeys(result, seen, factors)
        addMapKeys(result, seen, defaults)
        return result
    }

    function addOption(result, seen, key, label) {
        if (key === undefined || key === null || seen[key])
            return
        seen[key] = true
        result.push({ key: key, label: label })
    }

    function addMapKeys(result, seen, values) {
        if (!values)
            return
        for (var key in values) {
            if (!seen[key])
                addOption(result, seen, key, fallbackLabel(key))
        }
    }

    function fallbackLabel(key) {
        var parts = String(key).replace(/_/g, " ").split(" ")
        for (var i = 0; i < parts.length; i++) {
            if (parts[i].length > 0)
                parts[i] = parts[i].charAt(0).toUpperCase() + parts[i].slice(1).toLowerCase()
        }
        return parts.join(" ")
    }

    function format(value) {
        return Number(value).toString().replace(".", ",")
    }

    function defaultFor(key) {
        if (defaults && defaults[key] !== undefined)
            return defaults[key]
        return 1
    }

    function initialFor(key) {
        if (factors && factors[key] !== undefined)
            return factors[key]
        return defaultFor(key)
    }

    function resetTo(source) {
        var values = {}
        for (var i = 0; i < mergedOptions.length; i++) {
            var key = mergedOptions[i].key
            var value = source && source[key] !== undefined ? source[key] : defaultFor(key)
            values[key] = format(value)
        }
        draftValues = values
    }

    function setValue(key, text) {
        var values = {}
        for (var existing in draftValues)
            values[existing] = draftValues[existing]
        values[key] = text
        draftValues = values
    }

    function applyValues() {
        var result = {}
        for (var i = 0; i < mergedOptions.length; i++) {
            var key = mergedOptions[i].key
            var text = draftValues[key] !== undefined
                       ? draftValues[key] : format(initialFor(key))
            var value = Number(text.replace(",", "."))
            if (!isFinite(value) || value <= 0) {
                errorLabel.visible = true
                return
            }
            result[key] = value
        }
        root.applied(result)
    }

    title: words.custom_bait_factors || "Násobky návnad"
    modal: true
    width: Math.min(660, parent ? Math.max(360, parent.width - 32) : 660)
    height: Math.min(
        parent && parent.height > 0 ? Math.max(360, parent.height - 48) : 660,
        270 + Math.ceil(mergedOptions.length / 2) * 36)
    anchors.centerIn: Overlay.overlay
    padding: 18

    onOpened: {
        errorLabel.visible = false
        resetTo(factors)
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
            text: root.words.bait_factors_note
                  || "Každá návnada má násobek ceny. 1 = bez vlivu, hodnota pod 1 cenu snižuje."
            color: Theme.muted
            font.pixelSize: 12
            wrapMode: Text.Wrap
        }

        Label {
            id: errorLabel
            objectName: "baitFactorsError"
            Layout.fillWidth: true
            visible: false
            text: root.words.bait_factors_invalid || "Zadej kladné číslo u každé návnady."
            color: Theme.danger
            font.pixelSize: 12
            font.weight: Font.DemiBold
            wrapMode: Text.Wrap
        }

        GridLayout {
            Layout.fillWidth: true
            columns: 2
            columnSpacing: 18
            rowSpacing: 6
            Repeater {
                model: root.mergedOptions
                delegate: RowLayout {
                    id: factorRow
                    // Qt boundary: Repeater supplies one {key, label} row.
                    required property var modelData
                    Layout.fillWidth: true
                    spacing: 8
                    Label {
                        Layout.fillWidth: true
                        text: factorRow.modelData.label
                        color: Theme.ink
                        font.pixelSize: 13
                        elide: Text.ElideRight
                    }
                    TextField {
                        objectName: "baitFactor_" + factorRow.modelData.key
                        Layout.preferredWidth: 76
                        text: root.draftValues[factorRow.modelData.key] !== undefined
                              ? root.draftValues[factorRow.modelData.key]
                              : root.format(root.initialFor(factorRow.modelData.key))
                        validator: DoubleValidator {
                            bottom: 0.000001
                            top: 1000000000
                        }
                        onTextEdited: root.setValue(factorRow.modelData.key, text)
                    }
                }
            }
        }

        Item { Layout.fillHeight: true }

        CheckBox {
            id: autoSyncBox
            objectName: "baitMultipliersAutoSync"
            Layout.fillWidth: true
            text: root.words.bait_multipliers_auto_sync || "Automaticky aktualizovat násobky ze serveru při spuštění"
            Accessible.name: text
            checked: root.autoSync
            onToggled: root.autoSyncToggled(checked)
        }
        Label {
            Layout.fillWidth: true
            text: root.words.bait_multipliers_auto_sync_desc || ""
            visible: text.length > 0
            color: Theme.muted
            font.pixelSize: 12
            wrapMode: Text.Wrap
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            ActionButton {
                objectName: "baitFactorsReset"
                text: root.words.reset_default || "Obnovit výchozí"
                onClicked: {
                    errorLabel.visible = false
                    root.resetTo({})
                }
            }
            Item { Layout.fillWidth: true }
            ActionButton {
                objectName: "baitFactorsCancel"
                text: root.words.cancel || "Zrušit"
                onClicked: root.close()
            }
            ActionButton {
                objectName: "baitFactorsApply"
                text: root.words.save || "Uložit"
                primary: true
                onClicked: root.applyValues()
            }
        }
    }
}
