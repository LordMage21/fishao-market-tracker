pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: root
    // Qt boundary: QVariantList of {key,label,value,fallback} rows from Market.locationFactorRows.
    property var rows: []
    // Qt boundary: QVariantMap of localized strings (Market.words).
    property var words: ({})
    // Qt boundary: QVariantMap of location key -> app default multiplier.
    property var defaults: ({})
    // Qt boundary: JavaScript object holding the edited text for each location.
    property var draftValues: ({})
    property bool autoSync: true
    signal autoSyncToggled(bool enabled)
    signal applied(var values)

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

    function resetAll() {
        var values = {}
        for (var i = 0; i < rows.length; i++)
            values[rows[i].key] = format(defaultFor(rows[i].key))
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
        }
        root.applied(result)
    }

    title: words.custom_location_factors || "Násobky lokací"
    modal: true
    width: Math.min(620, parent ? Math.max(360, parent.width - 32) : 620)
    height: Math.min(640, parent ? Math.max(320, parent.height - 48) : 640)
    anchors.centerIn: Overlay.overlay
    padding: 18

    onOpened: {
        errorLabel.visible = false
        draftValues = ({})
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

        GridView {
            objectName: "locationFactorList"
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            cellWidth: Math.floor(width / 2)
            cellHeight: 34
            model: root.rows
            ScrollBar.vertical: ScrollBar {}
            delegate: RowLayout {
                id: locationRow
                // Qt boundary: GridView supplies one row map from Market.locationFactorRows.
                required property var modelData
                width: GridView.view ? GridView.view.cellWidth : implicitWidth
                height: GridView.view ? GridView.view.cellHeight : implicitHeight
                spacing: 8
                Label {
                    Layout.fillWidth: true
                    text: locationRow.modelData.label
                    color: Theme.ink
                    font.pixelSize: 13
                    elide: Text.ElideRight
                }
                TextField {
                    objectName: "locationFactor_" + locationRow.modelData.key
                    Layout.preferredWidth: 86
                    // Keep a visible gap before the next column's name.
                    Layout.rightMargin: 18
                    text: root.draftFor(locationRow.modelData.key)
                    validator: DoubleValidator { bottom: 0.000001; top: 1000000000 }
                    onTextEdited: root.setValue(locationRow.modelData.key, text)
                }
            }
        }

        CheckBox {
            id: autoSyncBox
            objectName: "locationMultipliersAutoSync"
            Layout.fillWidth: true
            text: root.words.location_multipliers_auto_sync || "Automaticky aktualizovat násobky ze serveru při spuštění"
            Accessible.name: text
            checked: root.autoSync
            onToggled: root.autoSyncToggled(checked)
        }
        Label {
            Layout.fillWidth: true
            text: root.words.location_multipliers_auto_sync_desc || ""
            visible: text.length > 0
            color: Theme.muted
            font.pixelSize: 12
            wrapMode: Text.Wrap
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
