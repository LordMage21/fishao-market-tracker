import QtQuick

Item {
    id: chart
    required property var history
    property string emptyText: ""
    property string sparseText: ""
    readonly property int plotLeft: 52
    readonly property int plotRight: width - 142
    readonly property int plotTop: 18
    readonly property int plotBottom: height - 34
    readonly property int plotWidth: Math.max(1, plotRight - plotLeft)
    property var frame: ({})
    property var hover: ({})
    onHoverChanged: surface.requestPaint()

    function refresh() {
        frame = history.frame(plotWidth)
        hover = {}
        surface.requestPaint()
    }
    function px(fraction) { return plotLeft + fraction * plotWidth }
    function py(value) {
        if (!frame.high && frame.high !== 0) return plotBottom
        return plotBottom - (value - frame.low) / Math.max(1e-9, frame.high - frame.low) * (plotBottom - plotTop)
    }
    function levelColor(key) {
        return key === "min" ? "#80603d" : key === "max" ? "#a04b35"
             : key === "typical" ? "#755692" : key === "custom" ? Theme.violet : Theme.blue
    }
    // Qt Canvas does not implement ctx.roundRect, so build the path manually.
    function roundedPath(ctx, x, y, w, h, r) {
        ctx.beginPath()
        ctx.moveTo(x + r, y)
        ctx.lineTo(x + w - r, y)
        ctx.quadraticCurveTo(x + w, y, x + w, y + r)
        ctx.lineTo(x + w, y + h - r)
        ctx.quadraticCurveTo(x + w, y + h, x + w - r, y + h)
        ctx.lineTo(x + r, y + h)
        ctx.quadraticCurveTo(x, y + h, x, y + h - r)
        ctx.lineTo(x, y + r)
        ctx.quadraticCurveTo(x, y, x + r, y)
        ctx.closePath()
    }

    onWidthChanged: refresh()
    onHeightChanged: refresh()
    Component.onCompleted: refresh()
    Connections {
        target: chart.history
        function onChanged() { chart.refresh() }
    }

    Canvas {
        id: surface
        anchors.fill: parent
        onPaint: {
            const ctx = getContext("2d")
            ctx.clearRect(0, 0, width, height)
            const f = chart.frame
            if (!f.runs) return
            const L = chart.plotLeft, R = chart.plotRight, T = chart.plotTop, B = chart.plotBottom
            ctx.font = "11px sans-serif"
            // y grid
            ctx.strokeStyle = "#e3ece9"; ctx.lineWidth = 1
            ctx.fillStyle = "#6b8183"; ctx.textAlign = "right"; ctx.textBaseline = "middle"
            for (const v of f.yTicks) {
                const y = chart.py(v)
                ctx.beginPath(); ctx.moveTo(L, y); ctx.lineTo(R, y); ctx.stroke()
                ctx.fillText(String(v), L - 8, y)
            }
            // x grid
            ctx.textAlign = "center"; ctx.textBaseline = "top"
            for (const tick of f.xTicks) {
                const x = chart.px(tick[0])
                ctx.strokeStyle = "#edf3f1"
                ctx.beginPath(); ctx.moveTo(x, T); ctx.lineTo(x, B); ctx.stroke()
                ctx.fillText(tick[1], x, B + 8)
            }
            // axes
            ctx.strokeStyle = "#b9cbc6"
            ctx.beginPath(); ctx.moveTo(L, T); ctx.lineTo(L, B); ctx.lineTo(R, B); ctx.stroke()
            ctx.textAlign = "right"; ctx.fillText("FB", L - 8, T - 10)
            // Tracker estimate band
            if (f.band.length === 2) {
                const y1 = chart.py(f.band[1]), y0 = chart.py(f.band[0])
                ctx.fillStyle = "#e7eefc"
                ctx.fillRect(L, y1, R - L, Math.max(2, y0 - y1))
                ctx.strokeStyle = Theme.blue; ctx.setLineDash([2, 4])
                for (const y of [y0, y1]) { ctx.beginPath(); ctx.moveTo(L, y); ctx.lineTo(R, y); ctx.stroke() }
                ctx.setLineDash([])
            }
            // Custom estimate band, always visible even when it matches Tracker.
            if (f.customBand.length === 2) {
                const y1 = chart.py(f.customBand[1]), y0 = chart.py(f.customBand[0])
                ctx.fillStyle = "rgba(117, 86, 146, 0.07)"
                ctx.fillRect(L, y1, R - L, Math.max(2, y0 - y1))
                ctx.strokeStyle = Theme.violet; ctx.setLineDash([6, 3])
                for (const y of [y0, y1]) { ctx.beginPath(); ctx.moveTo(L, y); ctx.lineTo(R, y); ctx.stroke() }
                ctx.setLineDash([])
            }
            // min/max/median/estimate reference lines
            for (const level of f.levels) {
                ctx.strokeStyle = chart.levelColor(level[1]); ctx.setLineDash([5, 4])
                ctx.beginPath(); ctx.moveTo(L, chart.py(level[0])); ctx.lineTo(R, chart.py(level[0])); ctx.stroke()
                ctx.setLineDash([])
            }
            // price runs, clipped to the plot; gaps stay gaps
            ctx.strokeStyle = Theme.teal; ctx.lineWidth = 2; ctx.lineJoin = "round"; ctx.lineCap = "round"
            for (const run of f.runs) {
                ctx.beginPath()
                for (let i = 0; i < run.length; i++) {
                    const x = Math.max(L, Math.min(R, chart.px(run[i][0])))
                    const y = chart.py(run[i][1])
                    if (i === 0) ctx.moveTo(x, y)
                    else ctx.lineTo(x, y)
                }
                ctx.stroke()
            }
            // markers at close zoom
            if (f.markers) {
                ctx.fillStyle = Theme.teal
                for (const run of f.runs) for (const point of run) {
                    const x = chart.px(point[0])
                    if (x < L || x > R) continue
                    ctx.beginPath(); ctx.arc(x, chart.py(point[1]), 3, 0, Math.PI * 2); ctx.fill()
                }
            }
            // level labels in the right gutter, de-collided
            const items = f.levels.map(l => ({ value: l[0], y: chart.py(l[0]), key: l[1], label: l[2] }))
            items.sort((a, b) => a.y - b.y)
            const gap = 16
            for (let i = 1; i < items.length; i++) items[i].y = Math.max(items[i].y, items[i - 1].y + gap)
            if (items.length) {
                items[items.length - 1].y = Math.min(items[items.length - 1].y, B - 6)
                for (let i = items.length - 2; i >= 0; i--) items[i].y = Math.min(items[i].y, items[i + 1].y - gap)
            }
            ctx.textAlign = "left"; ctx.textBaseline = "middle"
            for (const item of items) {
                const color = chart.levelColor(item.key)
                ctx.strokeStyle = color
                ctx.beginPath(); ctx.moveTo(R, chart.py(item.value)); ctx.lineTo(R + 8, item.y); ctx.stroke()
                ctx.fillStyle = color; ctx.font = "bold 11px sans-serif"
                ctx.fillText(item.label, R + 12, item.y)
                ctx.font = "11px sans-serif"
            }
            // hover crosshair, price line and tooltip
            const h = chart.hover
            if (h.x !== undefined) {
                const x = chart.px(h.x), y = chart.py(h.price)
                // Horizontal price line in the same style as the median reference.
                ctx.strokeStyle = Theme.teal; ctx.lineWidth = 1; ctx.setLineDash([5, 4])
                ctx.beginPath(); ctx.moveTo(L, y); ctx.lineTo(R, y); ctx.stroke()
                ctx.setLineDash([])
                // Price value tag in the right gutter.
                ctx.font = "bold 11px sans-serif"
                const value = h.value || ""
                const vw = Math.max(42, ctx.measureText(value).width + 14)
                const vh = 20
                const vx = R + 8
                const vy = Math.min(B - vh, Math.max(T, y - vh / 2))
                ctx.fillStyle = "white"; ctx.strokeStyle = Theme.teal
                chart.roundedPath(ctx, vx, vy, vw, vh, 4); ctx.fill(); ctx.stroke()
                ctx.fillStyle = Theme.teal; ctx.textAlign = "left"; ctx.textBaseline = "middle"
                ctx.fillText(value, vx + 7, vy + vh / 2)
                ctx.strokeStyle = "#778e9a"; ctx.setLineDash([2, 3])
                ctx.beginPath(); ctx.moveTo(x, T); ctx.lineTo(x, B); ctx.stroke()
                ctx.setLineDash([])
                ctx.fillStyle = Theme.teal; ctx.strokeStyle = Theme.paper; ctx.lineWidth = 2
                ctx.beginPath(); ctx.arc(x, y, 5, 0, Math.PI * 2); ctx.fill(); ctx.stroke()
                const title = h.label, sub = h.source
                ctx.font = "bold 12px sans-serif"
                const tw = Math.max(ctx.measureText(title).width, ctx.measureText(sub).width) + 20
                ctx.font = "11px sans-serif"
                const th = 44
                let tx = Math.min(R - tw - 2, Math.max(L + 2, x + 12))
                let ty = Math.min(B - th - 2, Math.max(T + 2, y - th - 10))
                ctx.fillStyle = "white"; ctx.strokeStyle = "#a4b5c1"
                chart.roundedPath(ctx, tx, ty, tw, th, 6); ctx.fill(); ctx.stroke()
                ctx.fillStyle = Theme.ink; ctx.textAlign = "left"; ctx.textBaseline = "top"
                ctx.font = "bold 12px sans-serif"; ctx.fillText(title, tx + 10, ty + 8)
                ctx.font = "11px sans-serif"; ctx.fillStyle = "#6b8183"; ctx.fillText(sub, tx + 10, ty + 26)
            }
            // empty / sparse notes
            if (chart.history.pointCount === 0) {
                ctx.fillStyle = Theme.muted; ctx.textAlign = "center"; ctx.font = "bold 13px sans-serif"
                ctx.fillText(chart.emptyText, (L + R) / 2, (T + B) / 2)
            } else if (chart.history.pointCount < 3) {
                ctx.fillStyle = Theme.muted; ctx.textAlign = "left"; ctx.font = "11px sans-serif"
                ctx.fillText(chart.sparseText, L + 10, T + 8)
            }
        }
    }

    MouseArea {
        anchors.fill: parent
        hoverEnabled: true
        acceptedButtons: Qt.NoButton
        onPositionChanged: mouse => {
            const fx = (mouse.x - chart.plotLeft) / chart.plotWidth
            chart.hover = chart.history.pick(fx, 14 / chart.plotWidth)
            surface.requestPaint()
        }
        onExited: {
            chart.hover = {}
            surface.requestPaint()
        }
    }
}
