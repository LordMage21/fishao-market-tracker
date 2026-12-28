pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: root
    // Qt boundary: QVariantMap of formula values from Market.customConfig.
    property var values: ({})
    // Qt boundary: QVariantMap of default formula values from Market.customDefaults.
    property var defaults: ({})
    // Qt boundary: QVariantMap of localized strings (Market.words).
    property var words: ({})
    property bool autoSync: true
    signal autoSyncToggled(bool enabled)
    signal applied(var values)

    function format(value) {
        return Number(value).toString().replace(".", ",")
    }

    function parse(field) {
        return Number(field.text.replace(",", "."))
    }

    function load(config) {
        var source = config || ({})
        factorField.text = format(source["global"])
        var base = source["base"] || []
        base1Field.text = format(base[0])
        base2Field.text = format(base[1])
        base3Field.text = format(base[2])
        base4Field.text = format(base[3])
        base5Field.text = format(base[4])
        stepField.text = format(source["level_step"])
        rangeLowField.text = format(source["range_low"])
        rangeHighField.text = format(source["range_high"])
        shinyField.text = format(source["shiny_factor"])
        errorLabel.visible = false
    }

    function applyValues() {
        var result = {
            global: parse(factorField),
            base: [parse(base1Field), parse(base2Field), parse(base3Field),
                   parse(base4Field), parse(base5Field)],
            level_step: parse(stepField),
            range_low: parse(rangeLowField),
            range_high: parse(rangeHighField),
            shiny_factor: parse(shinyField),
        }
        if (!isFinite(result.global) || result.global <= 0
                || !isFinite(result.level_step) || result.level_step <= 0
                || !isFinite(result.range_low) || result.range_low <= 0
                || !isFinite(result.range_high) || result.range_high < result.range_low
                || !isFinite(result.shiny_factor) || result.shiny_factor < 1
                || result.base.some(value => !isFinite(value) || value <= 0)) {
            errorLabel.visible = true
            return
        }
        root.applied(result)
    }

    title: words.custom_estimate || "Vlastní odhad"
    modal: true
    width: 470
    anchors.centerIn: Overlay.overlay
    padding: 18

    onOpened: load(values)

    background: Rectangle {
        color: Theme.paper
        border.color: Theme.line
        radius: 10
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 8

        Label {
            Layout.fillWidth: true
            text: root.words.custom_formula_note || ""
            color: Theme.muted
            font.pixelSize: 12
            wrapMode: Text.Wrap
        }

        Label {
            id: errorLabel
            objectName: "customFormulaError"
            Layout.fillWidth: true
            visible: false
            text: root.words.custom_formula_invalid || "Vlastní odhad nelze uložit."
            color: Theme.danger
            font.pixelSize: 12
            font.weight: Font.DemiBold
            wrapMode: Text.Wrap
        }

        GridLayout {
            Layout.fillWidth: true
            columns: 2
            columnSpacing: 12
            rowSpacing: 6
            Label { text: root.words.custom_factor }
            TextField {
                id: factorField
                objectName: "customFactor"
                Layout.fillWidth: true
                validator: DoubleValidator { bottom: 0.0001; top: 1000000000 }
            }
            Label { text: (root.words.custom_base || "").replace("{stars}", "1") }
            TextField {
                id: base1Field
                Layout.fillWidth: true
                validator: DoubleValidator { bottom: 0.0001; top: 1000000000 }
            }
            Label { text: (root.words.custom_base || "").replace("{stars}", "2") }
            TextField {
                id: base2Field
                Layout.fillWidth: true
                validator: DoubleValidator { bottom: 0.0001; top: 1000000000 }
            }
            Label { text: (root.words.custom_base || "").replace("{stars}", "3") }
            TextField {
                id: base3Field
                Layout.fillWidth: true
                validator: DoubleValidator { bottom: 0.0001; top: 1000000000 }
            }
            Label { text: (root.words.custom_base || "").replace("{stars}", "4") }
            TextField {
                id: base4Field
                Layout.fillWidth: true
                validator: DoubleValidator { bottom: 0.0001; top: 1000000000 }
            }
            Label { text: (root.words.custom_base || "").replace("{stars}", "5") }
            TextField {
                id: base5Field
                Layout.fillWidth: true
                validator: DoubleValidator { bottom: 0.0001; top: 1000000000 }
            }
            Label { text: root.words.custom_level_step }
            TextField {
                id: stepField
                Layout.fillWidth: true
                validator: DoubleValidator { bottom: 0.0001; top: 1000000000 }
            }
            RowLayout {
                Layout.columnSpan: 2
                Layout.fillWidth: true
                spacing: 8
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    Label { text: root.words.custom_range_low }
                    TextField {
                        id: rangeLowField
                        objectName: "customRangeLow"
                        Layout.fillWidth: true
                        validator: DoubleValidator { bottom: 0.0001; top: 1000 }
                    }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    Label { text: root.words.custom_range }
                    TextField {
                        id: rangeHighField
                        objectName: "customRangeHigh"
                        Layout.fillWidth: true
                        validator: DoubleValidator { bottom: 0.0001; top: 1000 }
                    }
                }
            }
            Label { text: root.words.custom_shiny_factor }
            TextField {
                id: shinyField
                objectName: "customShinyFactor"
                Layout.fillWidth: true
                validator: DoubleValidator { bottom: 1; top: 1000 }
            }
        }

        CheckBox {
            id: autoSyncBox
            objectName: "customEstimateAutoSync"
            Layout.fillWidth: true
            text: root.words.custom_estimate_auto_sync || "Automaticky aktualizovat hodnoty ze serveru při spuštění"
            Accessible.name: text
            checked: root.autoSync
            onToggled: root.autoSyncToggled(checked)
        }
        Label {
            Layout.fillWidth: true
            text: root.words.custom_estimate_auto_sync_desc || ""
            visible: text.length > 0
            color: Theme.muted
            font.pixelSize: 12
            wrapMode: Text.Wrap
        }

        RowLayout {
            Layout.fillWidth: true
            ActionButton {
                objectName: "customFormulaReset"
                text: root.words.reset_default || "Obnovit výchozí"
                onClicked: root.load(root.defaults)
            }
            Item { Layout.fillWidth: true }
            ActionButton {
                objectName: "customFormulaCancel"
                text: root.words.cancel || "Zrušit"
                onClicked: root.close()
            }
            ActionButton {
                objectName: "customFormulaSave"
                text: root.words.save || "Uložit"
                primary: true
                onClicked: root.applyValues()
            }
        }
    }
}
