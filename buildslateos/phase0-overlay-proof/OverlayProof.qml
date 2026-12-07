import QtQuick
import QtQuick.Window
import QtQuick.Controls
import QtQuick.Layouts

Window {
    id: root
    visible: false
    width: 410
    height: 760
    minimumWidth: 390
    minimumHeight: 620
    title: "BuildSlateOS — Phase 0 LayerOverlay Proof"
    color: "transparent"
    flags: Qt.FramelessWindowHint | Qt.Window

    // ESC closes the proof cleanly
    Shortcut {
        sequence: "Escape"
        onActivated: proof.quitProof()
    }

    Rectangle {
        id: panel
        anchors.fill: parent
        radius: 16
        color: proof.passed ? "#eb0b0e15" : "#f5160c10"
        border.width: 2
        border.color: proof.passed ? "#38bdf8" : "#ef4444"

        // Top 2-tone BuildSlateOS accent hairline (lightweight, zero blur shader)
        Rectangle {
            anchors.top: parent.top
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.margins: 2
            height: 4
            radius: 2
            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop { position: 0.0; color: proof.passed ? "#38bdf8" : "#ef4444" }
                GradientStop { position: 1.0; color: proof.passed ? "#a855f7" : "#f97316" }
            }
        }

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 18
            spacing: 12

            // Header row
            RowLayout {
                Layout.fillWidth: true
                spacing: 10

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2

                    Text {
                        text: "BuildSlateOS"
                        color: "#f8fafc"
                        font.pixelSize: 20
                        font.weight: Font.Bold
                    }
                    Text {
                        text: "Phase 0 · LayerOverlay Proof (" + proof.versionLabel + ")"
                        color: "#94a3b8"
                        font.pixelSize: 12
                    }
                }

                Rectangle {
                    radius: 6
                    color: proof.passed ? "#163547" : "#451419"
                    border.width: 1
                    border.color: proof.passed ? "#38bdf8" : "#ef4444"
                    implicitWidth: statusLbl.implicitWidth + 18
                    implicitHeight: 28

                    Text {
                        id: statusLbl
                        anchors.centerIn: parent
                        text: proof.passed ? "LAYER OVERLAY OK" : "OVERLAY FAILED"
                        color: proof.passed ? "#7dd3fc" : "#fca5a5"
                        font.pixelSize: 11
                        font.weight: Font.Bold
                    }
                }
            }

            // Verdict / test instructions box
            Rectangle {
                Layout.fillWidth: true
                radius: 10
                color: proof.passed ? "#121a29" : "#2a1215"
                border.width: 1
                border.color: proof.passed ? "#24344d" : "#7f1d1d"
                implicitHeight: verdictCol.implicitHeight + 20

                ColumnLayout {
                    id: verdictCol
                    anchors.fill: parent
                    anchors.margins: 10
                    spacing: 6

                    Text {
                        Layout.fillWidth: true
                        text: proof.summary
                        color: proof.passed ? "#e2e8f0" : "#fecaca"
                        font.pixelSize: 12
                        font.weight: Font.DemiBold
                        wrapMode: Text.WordWrap
                    }

                    Text {
                        Layout.fillWidth: true
                        visible: proof.passed
                        text: "1. Keep this panel open.\n2. Launch any fullscreen Steam game or fullscreen YouTube / MPV video.\n3. Confirm this panel stays visibly ON TOP of it, then take a screenshot or share phase0.log."
                        color: "#94a3b8"
                        font.pixelSize: 11
                        lineHeight: 1.35
                        wrapMode: Text.WordWrap
                    }

                    Text {
                        Layout.fillWidth: true
                        visible: !proof.passed
                        text: "Stopped honestly with NO fallback to LayerTop or X11. Please send a screenshot of this panel or ~/.cache/buildui/phase0.log."
                        color: "#fca5a5"
                        font.pixelSize: 11
                        lineHeight: 1.35
                        wrapMode: Text.WordWrap
                    }
                }
            }

            // Screenshot-ready Diagnostics Table
            Rectangle {
                Layout.fillWidth: true
                Layout.fillHeight: true
                radius: 10
                color: "#0f1420"
                border.width: 1
                border.color: "#1e293b"

                Flickable {
                    anchors.fill: parent
                    anchors.margins: 12
                    contentWidth: width
                    contentHeight: diagCol.implicitHeight
                    clip: true

                    ColumnLayout {
                        id: diagCol
                        width: parent.width
                        spacing: 8

                        Text {
                            text: "LIVE DIAGNOSTICS"
                            color: "#38bdf8"
                            font.pixelSize: 11
                            font.weight: Font.Bold
                            font.letterSpacing: 1.1
                        }

                        component DiagRow: ColumnLayout {
                            property string k: ""
                            property string v: ""
                            property color valueColor: "#f1f5f9"
                            Layout.fillWidth: true
                            spacing: 1

                            Text {
                                text: k
                                color: "#64748b"
                                font.pixelSize: 10
                                font.weight: Font.DemiBold
                            }
                            Text {
                                Layout.fillWidth: true
                                text: v
                                color: valueColor
                                font.family: "monospace"
                                font.pixelSize: 11
                                wrapMode: Text.WrapAnywhere
                            }
                        }

                        DiagRow { k: "QT / PYSIDE6"; v: proof.qtVersion }
                        DiagRow { k: "COMPOSITOR"; v: proof.compositor }
                        DiagRow { k: "PLATFORM & SHELL"; v: proof.platformInfo }
                        DiagRow {
                            k: "CONFIRMED LAYER"
                            v: proof.confirmedLayer
                            valueColor: proof.passed ? "#4ade80" : "#f87171"
                        }
                        DiagRow { k: "CONFIRMED ANCHORS"; v: proof.confirmedAnchors }
                        DiagRow { k: "KEYBOARD INTERACTIVITY"; v: proof.confirmedKeyboard }
                        DiagRow { k: "EXCLUSIVE ZONE & SCOPE"; v: proof.confirmedZoneScope }
                        DiagRow { k: "C++ HELPER"; v: proof.helperStatus }
                        DiagRow { k: "WINDOW GEOMETRY"; v: proof.geometryText }
                        DiagRow { k: "LOG FILE"; v: proof.logPath }

                        Rectangle {
                            Layout.fillWidth: true
                            height: 1
                            color: "#1e293b"
                        }

                        DiagRow {
                            k: "ERRORS"
                            v: proof.errorsText
                            valueColor: proof.passed ? "#4ade80" : "#fca5a5"
                        }
                    }
                }
            }

            // Toast feedback line
            Text {
                Layout.fillWidth: true
                visible: proof.toastText.length > 0
                text: proof.toastText
                color: "#7dd3fc"
                font.pixelSize: 11
                elide: Text.ElideRight
            }

            // Action Buttons
            GridLayout {
                Layout.fillWidth: true
                columns: 2
                columnSpacing: 8
                rowSpacing: 8

                Button {
                    Layout.fillWidth: true
                    visible: proof.passed
                    text: proof.keyboardModeCode === 0 ? "Keyboard: None (Click-Through)" : "Keyboard: OnDemand"
                    onClicked: proof.toggleKeyboardMode()
                    contentItem: Text {
                        text: parent.text
                        color: "#f8fafc"
                        font.pixelSize: 11
                        font.weight: Font.DemiBold
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                        elide: Text.ElideRight
                    }
                    background: Rectangle {
                        radius: 8
                        color: parent.hovered ? "#1e3a5f" : "#162438"
                        border.width: 1
                        border.color: "#38bdf8"
                        implicitHeight: 36
                    }
                }

                Button {
                    Layout.fillWidth: true
                    text: "Refresh & Save Log"
                    onClicked: proof.refreshDiagnostics()
                    contentItem: Text {
                        text: parent.text
                        color: "#e2e8f0"
                        font.pixelSize: 11
                        font.weight: Font.DemiBold
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                    }
                    background: Rectangle {
                        radius: 8
                        color: parent.hovered ? "#273449" : "#1a2232"
                        border.width: 1
                        border.color: "#334155"
                        implicitHeight: 36
                    }
                }

                Button {
                    Layout.fillWidth: true
                    text: "Copy Log Path"
                    onClicked: proof.copyLogPath()
                    contentItem: Text {
                        text: parent.text
                        color: "#e2e8f0"
                        font.pixelSize: 11
                        font.weight: Font.DemiBold
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                    }
                    background: Rectangle {
                        radius: 8
                        color: parent.hovered ? "#273449" : "#1a2232"
                        border.width: 1
                        border.color: "#334155"
                        implicitHeight: 36
                    }
                }

                Button {
                    Layout.fillWidth: true
                    text: "Close Proof (Esc)"
                    onClicked: proof.quitProof()
                    contentItem: Text {
                        text: parent.text
                        color: "#ffffff"
                        font.pixelSize: 11
                        font.weight: Font.Bold
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                    }
                    background: Rectangle {
                        radius: 8
                        color: parent.hovered ? "#dc2626" : "#991b1b"
                        border.width: 1
                        border.color: "#ef4444"
                        implicitHeight: 36
                    }
                }
            }
        }
    }
}
