pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: root
    // Qt boundary: QVariantList of {key,label,level,value,fallback,effective} rows from Market.locationFactorRows.
    property var rows: []
    // Qt boundary: QVariantMap of localized strings (Market.words).
    property var words: ({})
    // Qt boundary: QVariantMap of location key -> app default multiplier.
    property var defaults: ({})
    property real globalFactor: 0.9
    // Qt boundary: JavaScript object holding the edited text for each location.
    property var draftValues: ({})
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

    function effectiveFor(key) {
        var value = Number(String(draftFor(key)).replace(",", "."))
        return isFinite(value) ? format(value * globalFactor) : "—"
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

        ListView {
            objectName: "locationFactorList"
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            spacing: 6
            model: root.rows
            ScrollBar.vertical: ScrollBar {}
            delegate: RowLayout {
                id: locationRow
                // Qt boundary: ListView supplies one row map from Market.locationFactorRows.
                required property var modelData
                width: ListView.view ? ListView.view.width : implicitWidth
                spacing: 8
                Label {
                    Layout.fillWidth: true
                    text: locationRow.modelData.label
                    color: Theme.ink
                    font.pixelSize: 13
                    elide: Text.ElideRight
                }
                Label {
                    text: (root.words.location_level || "level {level}").replace(
                        "{level}", locationRow.modelData.level)
                    color: Theme.muted
                    font.pixelSize: 12
                }
                TextField {
                    objectName: "locationFactor_" + locationRow.modelData.key
                    Layout.preferredWidth: 86
                    text: root.draftFor(locationRow.modelData.key)
                    validator: DoubleValidator { bottom: 0.000001; top: 1000000000 }
                    onTextEdited: root.setValue(locationRow.modelData.key, text)
                }
                Label {
                    Layout.preferredWidth: 96
                    text: (root.words.location_effective || "effective {value}×").replace(
                        "{value}", root.effectiveFor(locationRow.modelData.key))
                    color: Theme.muted
                    font.pixelSize: 12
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
