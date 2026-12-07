import QtQuick
import QtQuick.Window

Window {
    id: splashWin
    visible: false
    width: updater.initialWidth
    height: updater.initialHeight
    title: "Updating " + updater.productName
    color: updater.baseColor
    flags: Qt.FramelessWindowHint | Qt.Window | Qt.WindowStaysOnTopHint

    property real contentOpacity: 0.0
    property real contentScale: 0.96

    Component.onCompleted: {
        enterAnim.start()
    }

    Connections {
        target: updater
        function onFadeOutRequested() {
            exitAnim.start()
        }
    }

    ParallelAnimation {
        id: enterAnim
        NumberAnimation {
            target: splashWin
            property: "contentOpacity"
            from: 0.0
            to: 1.0
            duration: 280
            easing.type: Easing.OutCubic
        }
        NumberAnimation {
            target: splashWin
            property: "contentScale"
            from: 0.96
            to: 1.0
            duration: 320
            easing.type: Easing.OutCubic
        }
    }

    ParallelAnimation {
        id: exitAnim
        NumberAnimation {
            target: splashWin
            property: "contentOpacity"
            to: 0.0
            duration: 380
            easing.type: Easing.InOutCubic
        }
        NumberAnimation {
            target: splashWin
            property: "contentScale"
            to: 1.03
            duration: 380
            easing.type: Easing.InOutCubic
        }
        onFinished: updater.finishAfterFade()
    }

    Item {
        id: root
        anchors.fill: parent
        opacity: splashWin.contentOpacity
        scale: splashWin.contentScale
        focus: true

        Keys.onPressed: function(event) {
            if (!updater.hasError)
                return
            if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space) {
                updater.relaunchPrevious()
                event.accepted = true
            } else if (event.key === Qt.Key_Escape || event.key === Qt.Key_Backspace) {
                updater.closeSplash()
                event.accepted = true
            }
        }

        // Deep layered background (no shader blur dependencies)
        Rectangle {
            anchors.fill: parent
            gradient: Gradient {
                GradientStop { position: 0.0; color: updater.baseColor }
                GradientStop { position: 0.55; color: updater.surfaceColor }
                GradientStop { position: 1.0; color: updater.baseColor }
            }
        }

        // Slow-breathing atmospheric concentric aura circles
        Item {
            anchors.centerIn: parent
            width: Math.min(parent.width, parent.height) * 0.92
            height: width

            Rectangle {
                id: auraOuter
                anchors.centerIn: parent
                width: parent.width
                height: parent.height
                radius: width / 2
                color: updater.accent2Color
                opacity: 0.045

                SequentialAnimation on scale {
                    loops: Animation.Infinite
                    running: !updater.hasError
                    NumberAnimation { from: 0.92; to: 1.06; duration: 3600; easing.type: Easing.InOutSine }
                    NumberAnimation { from: 1.06; to: 0.92; duration: 3600; easing.type: Easing.InOutSine }
                }
            }

            Rectangle {
                id: auraMid
                anchors.centerIn: parent
                width: parent.width * 0.68
                height: width
                radius: width / 2
                color: updater.accentColor
                opacity: 0.06

                SequentialAnimation on scale {
                    loops: Animation.Infinite
                    running: !updater.hasError
                    NumberAnimation { from: 1.04; to: 0.90; duration: 2900; easing.type: Easing.InOutSine }
                    NumberAnimation { from: 0.90; to: 1.04; duration: 2900; easing.type: Easing.InOutSine }
                }
            }

            Rectangle {
                anchors.centerIn: parent
                width: parent.width * 0.42
                height: width
                radius: width / 2
                color: updater.accentColor
                opacity: 0.08
            }
        }

        // Subtle animated drifting grid lines for spatial depth
        Item {
            anchors.fill: parent
            opacity: 0.055
            Repeater {
                model: 7
                delegate: Rectangle {
                    required property int index
                    x: 0
                    y: Math.round((splashWin.height / 7) * index)
                    width: splashWin.width
                    height: 1
                    color: updater.accentColor
                }
            }
        }

        // Center Content Column
        Column {
            anchors.centerIn: parent
            width: Math.min(parent.width - 96, 660)
            spacing: 24

            // Animated Orbital BuildSlateOS Emblem
            Item {
                id: emblemBox
                width: 156
                height: 156
                anchors.horizontalCenter: parent.horizontalCenter

                // Outer faint static ring
                Rectangle {
                    anchors.centerIn: parent
                    width: 152
                    height: 152
                    radius: 76
                    color: "transparent"
                    border.width: 1
                    border.color: Qt.rgba(1, 1, 1, 0.10)
                }

                // Ring 1: Outer orbital arc + glowing satellite node
                Item {
                    id: orbitOuter
                    anchors.centerIn: parent
                    width: 148
                    height: 148

                    RotationAnimation on rotation {
                        from: 0
                        to: 360
                        duration: updater.phase === "done" ? 6000 : 2400
                        loops: Animation.Infinite
                        running: !updater.hasError
                    }

                    Canvas {
                        id: outerArcCanvas
                        anchors.fill: parent
                        onPaint: {
                            var ctx = getContext("2d")
                            ctx.clearRect(0, 0, width, height)
                            ctx.lineWidth = 3
                            ctx.lineCap = "round"
                            ctx.strokeStyle = updater.hasError ? "#f87171" : (updater.phase === "done" ? "#4ade80" : updater.accentColor)
                            ctx.beginPath()
                            ctx.arc(width / 2, height / 2, width / 2 - 4, -Math.PI * 0.6, Math.PI * 0.25)
                            ctx.stroke()
                        }
                        Connections {
                            target: updater
                            function onStateChanged() { outerArcCanvas.requestPaint() }
                        }
                    }

                    Rectangle {
                        width: 9
                        height: 9
                        radius: 4.5
                        x: parent.width / 2 + (parent.width / 2 - 4) * Math.cos(Math.PI * 0.25) - 4.5
                        y: parent.height / 2 + (parent.height / 2 - 4) * Math.sin(Math.PI * 0.25) - 4.5
                        color: updater.hasError ? "#f87171" : (updater.phase === "done" ? "#4ade80" : updater.accentColor)
                    }
                }

                // Ring 2: Counter-rotating inner orbital arc
                Item {
                    id: orbitInner
                    anchors.centerIn: parent
                    width: 116
                    height: 116

                    RotationAnimation on rotation {
                        from: 360
                        to: 0
                        duration: updater.phase === "done" ? 8000 : 1850
                        loops: Animation.Infinite
                        running: !updater.hasError
                    }

                    Canvas {
                        id: innerArcCanvas
                        anchors.fill: parent
                        onPaint: {
                            var ctx = getContext("2d")
                            ctx.clearRect(0, 0, width, height)
                            ctx.lineWidth = 2.5
                            ctx.lineCap = "round"
                            ctx.strokeStyle = updater.hasError ? "#fca5a5" : (updater.phase === "done" ? "#86efac" : updater.accent2Color)
                            ctx.beginPath()
                            ctx.arc(width / 2, height / 2, width / 2 - 4, Math.PI * 0.15, Math.PI * 1.15)
                            ctx.stroke()
                        }
                        Connections {
                            target: updater
                            function onStateChanged() { innerArcCanvas.requestPaint() }
                        }
                    }
                }

                // Center Slate Medallion
                Rectangle {
                    id: medallion
                    anchors.centerIn: parent
                    width: 78
                    height: 78
                    radius: 22
                    color: updater.surfaceColor
                    border.width: 2
                    border.color: updater.hasError ? "#f87171" : (updater.phase === "done" ? "#4ade80" : updater.accentColor)

                    SequentialAnimation on scale {
                        loops: Animation.Infinite
                        running: !updater.hasError && updater.phase !== "done"
                        NumberAnimation { from: 0.97; to: 1.03; duration: 1250; easing.type: Easing.InOutSine }
                        NumberAnimation { from: 1.03; to: 0.97; duration: 1250; easing.type: Easing.InOutSine }
                    }

                    // Layered BuildSlateOS geometric slate icon (or status glyph)
                    Item {
                        anchors.centerIn: parent
                        width: 40
                        height: 40
                        visible: !updater.hasError && updater.phase !== "done"

                        Rectangle {
                            x: 6
                            y: 5
                            width: 28
                            height: 7
                            radius: 3.5
                            color: updater.accentColor
                        }
                        Rectangle {
                            x: 3
                            y: 16
                            width: 34
                            height: 8
                            radius: 4
                            gradient: Gradient {
                                orientation: Gradient.Horizontal
                                GradientStop { position: 0.0; color: updater.accentColor }
                                GradientStop { position: 1.0; color: updater.accent2Color }
                            }
                        }
                        Rectangle {
                            x: 9
                            y: 28
                            width: 22
                            height: 7
                            radius: 3.5
                            color: updater.accent2Color
                            opacity: 0.85
                        }
                    }

                    Text {
                        anchors.centerIn: parent
                        visible: updater.phase === "done" && !updater.hasError
                        text: "\u2713"
                        color: "#4ade80"
                        font.pixelSize: 34
                        font.weight: Font.Black
                    }

                    Text {
                        anchors.centerIn: parent
                        visible: updater.hasError
                        text: "!"
                        color: "#f87171"
                        font.pixelSize: 34
                        font.weight: Font.Black
                    }
                }
            }

            // Title & Version Transition
            Column {
                width: parent.width
                spacing: 8

                Text {
                    anchors.horizontalCenter: parent.horizontalCenter
                    text: updater.productName
                    color: updater.fgColor
                    font.pixelSize: 32
                    font.weight: Font.Black
                    font.letterSpacing: 0.6
                }

                Text {
                    anchors.horizontalCenter: parent.horizontalCenter
                    text: updater.headline
                    color: updater.hasError ? "#fca5a5" : updater.accentColor
                    font.pixelSize: 17
                    font.weight: Font.Bold
                }

                Text {
                    width: parent.width
                    horizontalAlignment: Text.AlignHCenter
                    text: updater.detailText
                    color: updater.fg2Color
                    font.pixelSize: 13
                    font.weight: Font.Medium
                    wrapMode: Text.WordWrap
                }
            }

            // Version Transition Badge
            Rectangle {
                anchors.horizontalCenter: parent.horizontalCenter
                height: 30
                width: verTxt.implicitWidth + 28
                radius: 15
                color: Qt.rgba(1, 1, 1, 0.06)
                border.width: 1
                border.color: Qt.rgba(1, 1, 1, 0.14)

                Text {
                    id: verTxt
                    anchors.centerIn: parent
                    text: updater.versionTransitionText
                    color: updater.fgColor
                    font.pixelSize: 12
                    font.weight: Font.DemiBold
                }
            }

            // Smooth Animated Progress Track (Determinate + Indeterminate Shimmer)
            Item {
                visible: !updater.hasError
                width: Math.min(parent.width, 520)
                height: 32
                anchors.horizontalCenter: parent.horizontalCenter

                Rectangle {
                    id: barTrack
                    width: parent.width
                    height: 10
                    radius: 5
                    color: Qt.rgba(1, 1, 1, 0.10)
                    border.width: 1
                    border.color: Qt.rgba(1, 1, 1, 0.12)
                    clip: true

                    // Determinate fill bar
                    Rectangle {
                        id: barFill
                        visible: !updater.indeterminate
                        anchors.left: parent.left
                        anchors.top: parent.top
                        anchors.bottom: parent.bottom
                        width: Math.max(10, Math.round(parent.width * Math.max(0.0, Math.min(1.0, updater.progress))))
                        radius: 5

                        Behavior on width {
                            NumberAnimation { duration: 160; easing.type: Easing.OutCubic }
                        }

                        gradient: Gradient {
                            orientation: Gradient.Horizontal
                            GradientStop { position: 0.0; color: updater.accentColor }
                            GradientStop { position: 1.0; color: updater.accent2Color }
                        }

                        // Soft animated sheen sweeping along the active bar
                        Rectangle {
                            id: sheen
                            width: 72
                            height: parent.height
                            y: 0
                            color: Qt.rgba(1, 1, 1, 0.34)
                            radius: 5
                            visible: updater.phase !== "done"

                            NumberAnimation on x {
                                from: -72
                                to: Math.max(120, barTrack.width + 20)
                                duration: 1350
                                loops: Animation.Infinite
                                running: !updater.indeterminate && !updater.hasError && updater.phase !== "done"
                            }
                        }
                    }

                    // Indeterminate smooth gliding bar (closing / restarting)
                    Rectangle {
                        id: indetBar
                        visible: updater.indeterminate
                        y: 0
                        height: parent.height
                        width: Math.round(parent.width * 0.34)
                        radius: 5

                        gradient: Gradient {
                            orientation: Gradient.Horizontal
                            GradientStop { position: 0.0; color: "transparent" }
                            GradientStop { position: 0.35; color: updater.accentColor }
                            GradientStop { position: 0.65; color: updater.accent2Color }
                            GradientStop { position: 1.0; color: "transparent" }
                        }

                        NumberAnimation on x {
                            from: -indetBar.width
                            to: barTrack.width
                            duration: 1250
                            loops: Animation.Infinite
                            easing.type: Easing.InOutQuad
                            running: updater.indeterminate && !updater.hasError
                        }
                    }
                }

                Text {
                    anchors.right: parent.right
                    anchors.top: barTrack.bottom
                    anchors.topMargin: 6
                    text: updater.indeterminate ? "Working\u2026" : (Math.round(updater.progress * 100) + "%")
                    color: updater.fg2Color
                    font.pixelSize: 11
                    font.weight: Font.DemiBold
                }

                Text {
                    anchors.left: parent.left
                    anchors.top: barTrack.bottom
                    anchors.topMargin: 6
                    text: "github.com/LocalEClown/BuildSlateOS"
                    color: updater.fg2Color
                    opacity: 0.78
                    font.pixelSize: 11
                }
            }

            // 4-Stage Pipeline Indicator (Close -> Download -> Install -> Restart)
            Row {
                visible: !updater.hasError
                anchors.horizontalCenter: parent.horizontalCenter
                spacing: 14

                Repeater {
                    model: [
                        { step: 0, label: "Close App" },
                        { step: 1, label: "Download" },
                        { step: 2, label: "Install" },
                        { step: 3, label: "Restart" }
                    ]

                    delegate: Row {
                        required property var modelData
                        readonly property bool isDone: updater.stageIndex > modelData.step || updater.phase === "done"
                        readonly property bool isActive: updater.stageIndex === modelData.step && updater.phase !== "done"
                        spacing: 6

                        Rectangle {
                            width: 18
                            height: 18
                            radius: 9
                            anchors.verticalCenter: parent.verticalCenter
                            color: isDone
                                   ? "#4ade80"
                                   : (isActive ? updater.accentColor : Qt.rgba(1, 1, 1, 0.12))

                            Text {
                                anchors.centerIn: parent
                                text: isDone ? "\u2713" : String(modelData.step + 1)
                                color: (isDone || isActive) ? "#090c12" : updater.fg2Color
                                font.pixelSize: 10
                                font.weight: Font.Bold
                            }
                        }

                        Text {
                            anchors.verticalCenter: parent.verticalCenter
                            text: modelData.label
                            color: isActive ? updater.fgColor : (isDone ? "#86efac" : updater.fg2Color)
                            font.pixelSize: 12
                            font.weight: isActive ? Font.Bold : Font.Medium
                        }
                    }
                }
            }

            // Error Recovery Panel (shown ONLY if download/install/relaunch fails)
            Rectangle {
                visible: updater.hasError
                width: parent.width
                height: errCol.implicitHeight + 32
                radius: 16
                color: "#291414"
                border.width: 2
                border.color: "#f87171"

                Column {
                    id: errCol
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: 16
                    spacing: 12

                    Text {
                        width: parent.width
                        text: updater.errorMessage
                        color: "#fecaca"
                        font.pixelSize: 12
                        font.family: "monospace"
                        wrapMode: Text.WrapAnywhere
                    }

                    Text {
                        width: parent.width
                        text: "Your previous BuildSlateOS files and settings remain safe. Full error details were written to phase1.log."
                        color: updater.fg2Color
                        font.pixelSize: 11
                        wrapMode: Text.WordWrap
                    }

                    Row {
                        anchors.horizontalCenter: parent.horizontalCenter
                        spacing: 12

                        Rectangle {
                            height: 40
                            width: relTxt.implicitWidth + 28
                            radius: 10
                            color: updater.accentColor

                            Text {
                                id: relTxt
                                anchors.centerIn: parent
                                text: "Relaunch BuildSlateOS (Enter)"
                                color: "#090c12"
                                font.pixelSize: 13
                                font.weight: Font.Bold
                            }

                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: updater.relaunchPrevious()
                            }
                        }

                        Rectangle {
                            height: 40
                            width: 112
                            radius: 10
                            color: Qt.rgba(1, 1, 1, 0.10)
                            border.width: 1
                            border.color: Qt.rgba(1, 1, 1, 0.22)

                            Text {
                                anchors.centerIn: parent
                                text: "Close (Esc)"
                                color: updater.fgColor
                                font.pixelSize: 13
                                font.weight: Font.Medium
                            }

                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: updater.closeSplash()
                            }
                        }
                    }
                }
            }
        }
    }
}
