import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import FishaoMarket 1.0

Rectangle {
    id: pane
    objectName: "catalogPane"
    required property Market market
    signal customEstimateRequested()
    signal exceptionsRequested()
    signal zoneGuideRequested(string section)
    readonly property bool anyFilterPopupOpen: locationFilterDropdown.popupOpen
        || baitFilterDropdown.popupOpen
        || rarityFilterDropdown.popupOpen
        || collectionFilterDropdown.popupOpen
    // Qt boundary: QVariantMap of localized strings (Market.words), cached for teardown.
    property var cachedWords: ({})
    // Qt boundary: QVariantMap of localized strings (Market.words).
    readonly property var w: market ? market.words : cachedWords
    onMarketChanged: { if (market && market.words) cachedWords = market.words }
    Component.onCompleted: { if (market && market.words) cachedWords = market.words }
    readonly property Catalog cat: market ? market.catalog : null
    property alias searchText: search.text
    readonly property bool rangeColumn: width >= 1180
    readonly property bool daysColumn: width >= 1260
    readonly property bool estimateColumn: width >= 820 && (market ? market.showDefaultEstimate : true)
    readonly property bool customColumn: width >= 920
    readonly property bool todayColumn: width >= 560
    readonly property bool changeColumn: width >= 660
    readonly property bool dateColumn: width >= 1390
    readonly property int rowHeight: 52
    // Kept untyped because anchor()/restoreAnchor() pass the whole object around.
    // Qt boundary: JavaScript anchor object {fish, offset} from anchor(), or null.
    property var savedAnchor: null
    // Qt boundary: JavaScript anchor object {fish, offset} from anchor(), or null.
    property var returnAnchor: null
    color: Theme.paper; radius: 12; border.color: Theme.line
    Accessible.name: w.catalog

    function anchor() {
        if (!market || !list.count) return null
        const top = Math.max(0, list.contentY - list.originY)
        const index = Math.min(list.count - 1, Math.floor(top / rowHeight))
        return { fish: market.catalog.idAt(index), offset: top - index * rowHeight }
    }
    function restoreAnchor(a) {
        if (!a || !market || !market.catalog) return
        const i = market.catalog.indexOf(a.fish)
        if (i < 0) return
        list.forceLayout()
        list.contentY = list.originY + Math.max(0, Math.min(i * rowHeight + a.offset, list.contentHeight - list.height))
    }
    function openFish(id) {
        if (id < 0 || !market) return
        closeFilterPopups()
        if (market.detailId < 0) returnAnchor = anchor()
        market.openFish(id)
    }
    function closeFilterPopups() {
        locationFilterDropdown.closePopup()
        baitFilterDropdown.closePopup()
        rarityFilterDropdown.closePopup()
        collectionFilterDropdown.closePopup()
    }
    function clearSearch() {
        search.clear()
        search.forceActiveFocus()
    }
    function toneColor(tone) {
        return tone === "up" ? Theme.up : tone === "down" ? Theme.down : Theme.muted
    }
    // Scene coordinates of a row's center, for tests that simulate a real click.
    property int testIndex: -1
    property string testRowCenter: ""
    property string testFishImageSource: ""
    onTestIndexChanged: {
        const item = list.itemAtIndex(testIndex)
        if (item) {
            const point = item.mapToItem(null, item.width / 2, item.height / 2)
            testRowCenter = point.x + "," + point.y
            testFishImageSource = ""
            const content = item.contentItem
            if (content) {
                for (let i = 0; i < content.children.length; i++) {
                    const child = content.children[i]
                    if (child.objectName === "fishImage")
                        testFishImageSource = String(child.source)
                }
            }
        } else {
            testRowCenter = "missing count=" + list.count + " w=" + list.width + " h=" + list.height
                    + " contentH=" + list.contentHeight
            testFishImageSource = "missing"
        }
    }
    function focusSearch() {
        search.forceActiveFocus()
        search.selectAll()
    }
    function moveSelection(delta) {
        if (!market || !market.catalog) return
        const current = market.catalog.indexOf(market.selectedId)
        const next = Math.max(0, Math.min(list.count - 1, current + delta))
        if (next < list.count) {
            market.selectFish(market.catalog.idAt(next))
            list.positionViewAtIndex(next, ListView.Contain)
        }
    }
    Connections {
        target: pane.market
        function onLanguageChanged() { if (pane.market && pane.market.words) pane.cachedWords = pane.market.words }
    }
    Connections {
        target: pane.cat
        function onReordering() { pane.savedAnchor = pane.anchor() }
        function onReordered() { pane.restoreAnchor(pane.savedAnchor); pane.savedAnchor = null }
    }

    component Heading: AbstractButton {
        required property string field
        implicitHeight: 32
        font.pixelSize: 12
        font.weight: Font.DemiBold
        contentItem: Text {
            text: parent.text + (pane.cat && pane.cat.sortKey === parent.field
                                ? (pane.cat.descending ? " ↓" : " ↑") : "")
            color: parent.visualFocus || (pane.cat && pane.cat.sortKey === parent.field) ? Theme.accent : Theme.muted
            font: parent.font
            horizontalAlignment: parent.field === "name" || parent.field === "rarity" ? Text.AlignLeft : Text.AlignRight
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
        }
        onClicked: {
            if (pane.cat) pane.cat.sortBy(field)
            list.positionViewAtBeginning()
        }
    }
    component Value: Text {
        color: Theme.ink
        font.pixelSize: 14
        horizontalAlignment: Text.AlignRight
        elide: Text.ElideRight
    }

    ColumnLayout {
        anchors.fill: parent; anchors.margins: 1; spacing: 0
        ColumnLayout {
            Layout.fillWidth: true
            Layout.margins: 16; spacing: 10
            ColumnLayout {
                id: titleBlock
                objectName: "titleBlock"
                Layout.fillWidth: true
                spacing: 1
                Label { text: pane.w.eyebrow; color: Theme.accent; font.pixelSize: 10; font.bold: true; font.letterSpacing: 1.25 }
                Label { text: pane.w.catalog; color: Theme.ink; font.pixelSize: 24; font.weight: Font.DemiBold }
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                VariantSwitch {
                    objectName: "variantSwitch"
                    Layout.alignment: Qt.AlignVCenter
                    Layout.preferredWidth: 168
                    Layout.fillWidth: false
                    words: pane.w; variant: pane.market ? pane.market.variant : 0
                    onChosen: value => { if (pane.market) pane.market.setVariant(value) }
                }
                TextField {
                    id: search; objectName: "catalogSearch"
                    Layout.fillWidth: true
                    Layout.minimumWidth: 160
                    Layout.maximumWidth: 240
                    Layout.alignment: Qt.AlignVCenter
                    implicitHeight: 38
                    leftPadding: 34; rightPadding: search.text.length > 0 ? 34 : 56
                    font.pixelSize: 14; color: Theme.ink
                    placeholderText: pane.w.search_hint
                    placeholderTextColor: Theme.muted
                    Accessible.name: pane.w.search
                    selectByMouse: true
                    background: Rectangle {
                        color: Theme.inputBg; radius: 7
                        border.color: search.activeFocus ? Theme.accent : Theme.inputBorder
                        border.width: search.activeFocus ? 2 : 1
                    }
                    SearchIcon {
                        objectName: "catalogSearchIcon"
                        anchors.left: parent.left
                        anchors.leftMargin: 11
                        anchors.verticalCenter: parent.verticalCenter
                        width: 15
                        height: 15
                        iconColor: search.activeFocus ? Theme.accent : Theme.muted
                    }
                    Rectangle {
                        objectName: "catalogSearchHintBadge"
                        anchors.right: parent.right
                        anchors.rightMargin: 8
                        anchors.verticalCenter: parent.verticalCenter
                        visible: search.text.length === 0 && !search.activeFocus
                        implicitHeight: 20
                        implicitWidth: shortcutHintLabel.implicitWidth + 10
                        radius: 4
                        color: Theme.surface
                        border.color: Theme.line
                        border.width: 1
                        Label {
                            id: shortcutHintLabel
                            anchors.centerIn: parent
                            text: "Ctrl+F"
                            color: Theme.muted
                            font.pixelSize: 10
                            font.weight: Font.DemiBold
                        }
                    }
                    onTextChanged: {
                        if (pane.cat) pane.cat.filter(text)
                        list.positionViewAtBeginning()
                    }
                    onAccepted: {
                        if (!pane.cat || !pane.market) return
                        const idx = pane.cat.indexOf(pane.market.selectedId)
                        pane.openFish(pane.cat.idAt(idx < 0 ? 0 : idx))
                    }
                    Keys.onDownPressed: { list.forceActiveFocus(); pane.moveSelection(1) }
                    Keys.onEscapePressed: event => {
                        if (pane.market && pane.market.detailId >= 0) pane.market.closeDetail()
                        else search.clear()
                        event.accepted = true
                    }
                    ToolButton {
                        anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                        visible: search.text.length > 0
                        text: "×"; Accessible.name: pane.w.clear
                        onClicked: { search.clear(); search.forceActiveFocus() }
                    }
                }
                Item { Layout.preferredWidth: 8 }
                RowLayout {
                    id: actions
                    objectName: "catalogActions"
                    Layout.alignment: Qt.AlignVCenter
                    spacing: 8
                    ActionButton {
                        objectName: "wikiAction"
                        text: pane.market && pane.market.wikiCooldown > 0
                              ? (pane.w.wiki_wait || "").replace("{seconds}", pane.market.wikiCooldown)
                              : (pane.w.wiki || "")
                        hint: pane.market && pane.market.wikiCooldown > 0
                              ? (pane.w.cooldown_hint || "").replace("{seconds}", pane.market.wikiCooldown)
                              : ""
                        primary: true
                        font.pixelSize: 13
                        Layout.preferredWidth: 178
                        Layout.minimumWidth: 140
                        Layout.fillWidth: false
                        enabled: pane.market ? (pane.market.ready && !pane.market.busy && pane.market.wikiCooldown === 0) : false
                        onClicked: if (pane.market) pane.market.updateFrom("wiki")
                    }
                    ActionButton {
                        objectName: "customAction"
                        text: (pane.w.custom_pricing || "") + (pane.market && pane.market.customModified ? " •" : "")
                        font.pixelSize: 13
                        Layout.preferredWidth: 130
                        Layout.minimumWidth: 100
                        Layout.fillWidth: false
                        enabled: pane.market ? (pane.market.ready && !pane.market.busy) : false
                        onClicked: pane.customEstimateRequested()
                    }
                    ActionButton {
                        objectName: "exceptionsManage"
                        text: pane.w.exception_manage
                        font.pixelSize: 13
                        Layout.preferredWidth: 160
                        Layout.minimumWidth: 130
                        Layout.fillWidth: false
                        enabled: pane.market.ready && !pane.market.busy
                        onClicked: pane.exceptionsRequested()
                    }
                }
                Item {
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    Layout.maximumWidth: 220
                }
            }
            RowLayout {
                id: filterRow
                objectName: "catalogFilterRow"
                Layout.fillWidth: true
                spacing: 8

                FilterDropdown {
                    id: locationFilterDropdown
                    objectName: "catalogLocationFilter"
                    controlPrefix: "catalogLocationFilter"
                    optionPrefix: "catalogLocationOption"
                    Layout.preferredWidth: 195
                    columns: 3
                    popupWidth: 620
                    options: pane.market ? pane.market.locationOptions : []
                    selectedKeys: pane.cat ? pane.cat.locationFilters : []
                    allLabel: pane.w.filter_all_locations || "All locations"
                    clearLabel: pane.w.filter_clear_locations || "Clear location filter"
                    selectedCountTemplate: pane.w.filter_selected_count || "Selected: {count}"
                    zoneGuideLabel: pane.w.zone_guide_button || "Mapa zón"
                    accessibleLabel: pane.w.filter_locations || "Locations"
                    controlEnabled: pane.market ? pane.market.ready : false
                    onPopupOpenChanged: if (popupOpen) {
                        baitFilterDropdown.closePopup()
                        rarityFilterDropdown.closePopup()
                        collectionFilterDropdown.closePopup()
                    }
                    onZoneGuideRequested: section => pane.zoneGuideRequested(section)
                    onToggled: key => {
                        if (pane.cat) pane.cat.toggleLocationFilter(key)
                        list.positionViewAtBeginning()
                    }
                    onCleared: {
                        if (pane.cat) pane.cat.clearLocationFilters()
                        list.positionViewAtBeginning()
                    }
                }

                FilterDropdown {
                    id: baitFilterDropdown
                    objectName: "catalogBaitFilter"
                    controlPrefix: "catalogBaitFilter"
                    optionPrefix: "catalogBaitOption"
                    Layout.preferredWidth: 170
                    columns: 2
                    popupWidth: 420
                    options: pane.market ? pane.market.baitOptions : []
                    selectedKeys: pane.cat ? pane.cat.baitFilters : []
                    allLabel: pane.w.filter_all_baits || "All baits"
                    clearLabel: pane.w.filter_clear_baits || "Clear bait filter"
                    selectedCountTemplate: pane.w.filter_selected_count || "Selected: {count}"
                    accessibleLabel: pane.w.filter_baits || "Baits"
                    controlEnabled: pane.market ? pane.market.ready : false
                    onPopupOpenChanged: if (popupOpen) {
                        locationFilterDropdown.closePopup()
                        rarityFilterDropdown.closePopup()
                        collectionFilterDropdown.closePopup()
                    }
                    onToggled: key => {
                        if (pane.cat) pane.cat.toggleBaitFilter(key)
                        list.positionViewAtBeginning()
                    }
                    onCleared: {
                        if (pane.cat) pane.cat.clearBaitFilters()
                        list.positionViewAtBeginning()
                    }
                }

                FilterDropdown {
                    id: rarityFilterDropdown
                    objectName: "catalogRarityFilter"
                    controlPrefix: "catalogRarityFilter"
                    optionPrefix: "catalogRarityOption"
                    Layout.preferredWidth: 155
                    columns: 1
                    popupWidth: 220
                    options: pane.market ? pane.market.rarityOptions : []
                    selectedKeys: pane.cat ? pane.cat.rarityFilters : []
                    allLabel: pane.w.filter_all_rarity || "All rarities"
                    clearLabel: pane.w.filter_clear_rarity || "Clear rarity filter"
                    selectedCountTemplate: pane.w.filter_selected_count || "Selected: {count}"
                    accessibleLabel: pane.w.filter_rarity || "Rarity"
                    controlEnabled: pane.market ? pane.market.ready : false
                    onPopupOpenChanged: if (popupOpen) {
                        locationFilterDropdown.closePopup()
                        baitFilterDropdown.closePopup()
                        collectionFilterDropdown.closePopup()
                    }
                    onToggled: key => {
                        if (pane.cat) pane.cat.toggleRarityFilter(key)
                        list.positionViewAtBeginning()
                    }
                    onCleared: {
                        if (pane.cat) pane.cat.clearRarityFilters()
                        list.positionViewAtBeginning()
                    }
                }

                FilterDropdown {
                    id: collectionFilterDropdown
                    objectName: "catalogCollectionFilter"
                    controlPrefix: "catalogCollectionFilter"
                    optionPrefix: "catalogCollectionOption"
                    Layout.preferredWidth: 165
                    columns: 1
                    popupWidth: 230
                    options: pane.market ? pane.market.collectionOptions : []
                    selectedKeys: pane.cat ? pane.cat.collectionFilters : []
                    allLabel: pane.w.filter_all_collections || "All collections"
                    clearLabel: pane.w.filter_clear_collections || "Clear collection filter"
                    selectedCountTemplate: pane.w.filter_selected_count || "Selected: {count}"
                    accessibleLabel: pane.w.filter_collections || "Collections"
                    controlEnabled: pane.market ? pane.market.ready : false
                    onPopupOpenChanged: if (popupOpen) {
                        locationFilterDropdown.closePopup()
                        baitFilterDropdown.closePopup()
                        rarityFilterDropdown.closePopup()
                    }
                    onToggled: key => {
                        if (pane.cat) pane.cat.toggleCollectionFilter(key)
                        list.positionViewAtBeginning()
                    }
                    onCleared: {
                        if (pane.cat) pane.cat.clearCollectionFilters()
                        list.positionViewAtBeginning()
                    }
                }

                ActionButton {
                    objectName: "catalogClearFiltersButton"
                    visible: pane.cat ? pane.cat.activeFilterGroupCount >= 2 : false
                    text: pane.w.filter_clear_all || "Clear filters"
                    font.pixelSize: 12
                    implicitHeight: 34
                    onClicked: {
                        if (pane.cat) pane.cat.clearFilters()
                        list.positionViewAtBeginning()
                    }
                }

                Item { Layout.fillWidth: true }
            }
        }
        Rectangle {
            Layout.fillWidth: true; implicitHeight: 34; color: Theme.tableHeaderBg
            RowLayout {
                anchors.fill: parent; anchors.leftMargin: 16; anchors.rightMargin: 22; spacing: 10
                Item { Layout.preferredWidth: 64; Layout.preferredHeight: 1 }
                Heading { field: "name"; text: pane.w.name; Layout.fillWidth: true }
                Heading {
                    objectName: "rarityHeading"
                    field: "rarity"; text: pane.w.rarity
                    Layout.preferredWidth: 78
                }
                Heading {
                    objectName: "todayHeading"
                    field: "today"; text: pane.w.today
                    visible: pane.todayColumn; Layout.preferredWidth: 100
                }
                Heading {
                    objectName: "saleHeading"
                    field: "sale"; text: pane.w.sale_heading
                    Layout.preferredWidth: 120
                }
                Heading {
                    objectName: "changeHeading"
                    field: "change"; text: pane.w.change_typical
                    visible: pane.changeColumn; Layout.preferredWidth: 110
                }
                Heading { field: "typical"; text: pane.w.typical; Layout.preferredWidth: 100 }
                Heading { field: "observed"; text: pane.w.observed; visible: pane.rangeColumn; Layout.preferredWidth: 119 }
                Heading { field: "estimate"; text: pane.w.estimate; visible: pane.estimateColumn; Layout.preferredWidth: 113 }
                Heading {
                    field: "custom"
                    text: (pane.w.custom_estimate || "") + (pane.market && pane.market.customModified ? " •" : "")
                    visible: pane.customColumn
                    Layout.preferredWidth: 113
                }
                Heading { field: "days"; text: pane.w.days_short; visible: pane.daysColumn; Layout.preferredWidth: 100 }
                Heading { field: "latest"; text: pane.w.latest; visible: pane.dateColumn; Layout.preferredWidth: 112 }
            }
        }
        Item {
            Layout.fillWidth: true; Layout.fillHeight: true
            ListView {
                id: list; objectName: "catalogList"
                anchors.fill: parent; clip: true
                model: pane.cat
                reuseItems: true; currentIndex: -1
                boundsBehavior: Flickable.StopAtBounds
                keyNavigationEnabled: false; activeFocusOnTab: true
                Keys.onDownPressed: pane.moveSelection(1)
                Keys.onUpPressed: pane.moveSelection(-1)
                Keys.onReturnPressed: if (pane.market) pane.openFish(pane.market.selectedId)
                Keys.onEnterPressed: if (pane.market) pane.openFish(pane.market.selectedId)
                ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                delegate: ItemDelegate {
                    id: row
                    objectName: "fishRow"
                    required property int fishId
                    required property string fishName
                    required property string otherName
                    required property int rarity
                    required property string typicalText
                    required property string observedText
                    required property string estimateText
                    required property string customText
                    required property string todayText
                    required property string saleText
                    required property string saleHint
                    required property string saleTone
                    required property string changeText
                    required property string todayTone
                    required property string changeTone
                    required property int days
                    required property string latest
                    required property string exceptionState
                    required property string exceptionHint
                    readonly property bool picked: pane.market ? pane.market.selectedId === fishId : false
                    width: ListView.view.width; height: pane.rowHeight
                    leftPadding: 16; rightPadding: 22; topPadding: 0; bottomPadding: 0
                    hoverEnabled: true
                    focusPolicy: Qt.NoFocus
                    Accessible.name: fishName + ", " + pane.w.rarity + " " + rarity + " / 5, " + pane.w.today + " " + todayText + ", " + pane.w.sale_heading + " " + saleText + ", " + pane.w.change_typical + " " + changeText
                    // One click opens the fish detail; openFish selects the row too.
                    onClicked: pane.openFish(fishId)
                    background: Rectangle {
                        color: row.picked ? Theme.mint : (row.hovered ? Theme.rowHover : Theme.paper)
                        Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.rowDivider }
                        Rectangle { visible: row.picked; height: parent.height; width: 3; color: Theme.accent }
                    }
                    contentItem: RowLayout {
                        spacing: 10
                        Image {
                            objectName: "fishImage"
                            Layout.preferredWidth: 64
                            Layout.preferredHeight: 44
                            Layout.alignment: Qt.AlignVCenter
                            source: {
                                if (!market) return ""
                                market.assetRevision
                                return market.fishImageSource(row.fishId, market.assetRevision)
                            }
                            sourceSize.width: 128
                            sourceSize.height: 88
                            fillMode: Image.PreserveAspectFit
                            smooth: true
                            asynchronous: true
                        }
                        ColumnLayout {
                            Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 1
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 6
                                Text {
                                    Layout.fillWidth: true; text: row.fishName; font.pixelSize: 15
                                    font.weight: Font.DemiBold; color: Theme.ink; elide: Text.ElideRight
                                }
                                Rectangle {
                                    objectName: "fishExceptionBadge"
                                    visible: row.exceptionState.length > 0
                                    implicitHeight: 16
                                    implicitWidth: exShortText.implicitWidth + 8
                                    radius: 4
                                    color: row.exceptionState === "builtin" ? Theme.badgeAltBg
                                         : (row.exceptionState === "fixed" ? Theme.mint : Theme.badgeBg)
                                    border.width: 1
                                    border.color: row.exceptionState === "builtin" ? Theme.violet : Theme.blue
                                    HoverHandler { id: exBadgeHover }
                                    ToolTip.visible: exBadgeHover.hovered && row.exceptionHint.length > 0
                                    ToolTip.delay: 250
                                    ToolTip.text: row.exceptionHint
                                    Label {
                                        id: exShortText
                                        anchors.centerIn: parent
                                        text: row.exceptionState === "builtin"
                                              ? (pane.w.exception_badge_short_builtin || "SYS")
                                              : (row.exceptionState === "fixed"
                                                 ? (pane.w.exception_badge_short_custom || "VLA")
                                                 : (pane.w.exception_badge_short_both || "SYS+"))
                                        color: row.exceptionState === "builtin" ? Theme.violet : Theme.blue
                                        font.pixelSize: 9
                                        font.bold: true
                                    }
                                }
                            }
                            Text {
                                Layout.fillWidth: true; text: "#" + row.fishId + (row.otherName !== row.fishName ? "  ·  " + row.otherName : "")
                                color: Theme.muted; font.pixelSize: 11; elide: Text.ElideRight
                            }
                        }
                        RarityStars {
                            rating: row.rarity
                            visible: row.rarity > 0
                            Layout.preferredWidth: 78
                            Layout.alignment: Qt.AlignVCenter
                        }
                        Value {
                            text: "—"; visible: row.rarity === 0
                            Layout.preferredWidth: 78; color: Theme.muted
                        }
                        Value {
                            text: row.todayText; visible: pane.todayColumn
                            Layout.preferredWidth: 100; font.weight: Font.DemiBold
                            color: pane.toneColor(row.todayTone)
                        }
                        Value {
                            text: row.saleText; Layout.preferredWidth: 120
                            font.weight: Font.DemiBold
                            color: row.saleTone === "up" ? Theme.up : Theme.ink
                            HoverHandler { id: saleHover }
                            ToolTip.visible: saleHover.hovered
                            ToolTip.delay: 300
                            ToolTip.text: row.saleHint
                        }
                        Value {
                            text: row.changeText; visible: pane.changeColumn
                            Layout.preferredWidth: 110; font.weight: Font.DemiBold
                            color: pane.toneColor(row.changeTone)
                        }
                        Value { text: row.typicalText; font.weight: Font.DemiBold; Layout.preferredWidth: 100 }
                        Value { text: row.observedText; visible: pane.rangeColumn; Layout.preferredWidth: 119 }
                        Value { text: row.estimateText; visible: pane.estimateColumn; Layout.preferredWidth: 113; color: Theme.violet }
                        Value { text: row.customText; visible: pane.customColumn; Layout.preferredWidth: 113; color: Theme.blue }
                        Value { text: row.days; visible: pane.daysColumn; Layout.preferredWidth: 100 }
                        Value { text: row.latest; visible: pane.dateColumn; Layout.preferredWidth: 112 }
                    }
                }
            }
            ColumnLayout {
                anchors.centerIn: parent
                visible: list.count === 0
                spacing: 8
                Label {
                    Layout.alignment: Qt.AlignHCenter
                    text: pane.market && pane.market.ready ? (pane.w.no_results || "") : (pane.w.startup || "")
                    color: Theme.muted
                }
                ActionButton {
                    objectName: "catalogEmptyClearFiltersButton"
                    Layout.alignment: Qt.AlignHCenter
                    visible: pane.market && pane.market.ready && pane.cat ? pane.cat.activeFilterCount > 0 : false
                    text: pane.w.filter_clear_all || "Clear filters"
                    font.pixelSize: 12
                    onClicked: if (pane.cat) pane.cat.clearFilters()
                }
            }
        }
        Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.line }
        Label {
            Layout.fillWidth: true; Layout.margins: 12
            text: (pane.w.results || "").replace("{shown}", pane.cat ? pane.cat.count : 0).replace("{total}", pane.cat ? pane.cat.total : 0)
            color: Theme.muted; font.pixelSize: 13
            elide: Text.ElideRight
        }
    }
    function focusList() { list.forceActiveFocus() }
}
