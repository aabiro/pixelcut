/*
    SPDX-FileCopyrightText: 2016 Jean-Baptiste Mardelle <jb@kdenlive.org>
    This file is part of Kdenlive. See www.kdenlive.org.

    SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
*/

#include "qmlmanager.h"
#include "houseactions.h"
#include "kdenlivesettings.h"
#include "core.h"
#include "doc/docundostack.hpp"
#include "doc/kdenlivedoc.h"
#include "bin/model/markerlistmodel.hpp"
#include "monitor.h"
#include "monitorproxy.h"
#include "videowidget.h"

#include <QFontDatabase>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QQmlContext>
#include <QStringList>
#include <QQuickItem>
#include <QQuickWidget>

QmlManager::QmlManager(VideoWidget *view, Monitor *monitor)
    : QObject(monitor)
    , m_view(view)
    , m_monitor(monitor)
    , m_sceneType(SceneType::MonitorSceneNone)
{
}

SceneType::MonitorSceneType QmlManager::sceneType() const
{
    return m_sceneType;
}

void QmlManager::setProperty(const QString &name, const QVariant &value)
{
    if (auto *root = m_view->rootObject()) {
        root->setProperty(name.toUtf8().constData(), value);
    }
}

void QmlManager::blockSceneChange(bool block)
{
    m_sceneChangeBlocked = block;
}

void QmlManager::clearSceneType()
{
    m_sceneType = SceneType::MonitorSceneNone;
}

bool QmlManager::setScene(Kdenlive::MonitorId id, SceneType::MonitorSceneType type, QSize profile, double profileStretch, int duration)
{
    if (type == m_sceneType || m_sceneChangeBlocked) {
        // Scene type already active
        return false;
    }
    m_sceneType = type;
    QQuickItem *root = nullptr;
    m_view->setInitialProperties({{QStringLiteral("controller"), QVariant::fromValue(m_view->getControllerProxy())}});
    switch (type) {
    case SceneType::MonitorSceneGeometry:
        m_view->setSource(QUrl(QStringLiteral("qrc:/qt/qml/org/kde/kdenlive/MonitorGeometryScene.qml")));
        root = m_view->rootObject();
        QObject::connect(root, SIGNAL(effectChanged(QRectF)), m_monitor, SIGNAL(effectChanged(QRectF)), Qt::UniqueConnection);
        QObject::connect(root, SIGNAL(centersChanged()), this, SLOT(effectPolygonChanged()), Qt::UniqueConnection);
        root->setProperty("framesize", QRect(0, 0, profile.width(), profile.height()));
        break;
    case SceneType::MonitorSceneRotatedGeometry:
        m_view->setSource(QUrl(QStringLiteral("qrc:/qt/qml/org/kde/kdenlive/MonitorGeometryScene.qml")));
        root = m_view->rootObject();
        QObject::connect(root, SIGNAL(effectChanged(QRectF)), m_monitor, SIGNAL(effectChanged(QRectF)), Qt::UniqueConnection);
        QObject::connect(root, SIGNAL(centersChanged()), this, SLOT(effectPolygonChanged()), Qt::UniqueConnection);
        QObject::connect(root, SIGNAL(effectRotationChanged(double)), m_monitor, SIGNAL(effectRotationChanged(double)), Qt::UniqueConnection);
        root->setProperty("framesize", QRect(0, 0, profile.width(), profile.height()));
        root->setProperty("rotatable", true);
        break;
    case SceneType::MonitorSceneCorners:
        m_view->setSource(QUrl(QStringLiteral("qrc:/qt/qml/org/kde/kdenlive/MonitorCornerScene.qml")));
        root = m_view->rootObject();
        QObject::connect(root, SIGNAL(effectPolygonChanged()), this, SLOT(effectPolygonChanged()), Qt::UniqueConnection);
        root->setProperty("framesize", QRect(0, 0, profile.width(), profile.height()));
        root->setProperty("stretch", profileStretch);
        break;
    case SceneType::MonitorSceneRoto:
        m_view->setSource(QUrl(QStringLiteral("qrc:/qt/qml/org/kde/kdenlive/MonitorRotoScene.qml")));
        root = m_view->rootObject();
        QObject::connect(root, SIGNAL(effectPolygonChanged(QVariant, QVariant)), this, SLOT(effectRotoChanged(QVariant, QVariant)), Qt::UniqueConnection);
        root->setProperty("framesize", QRect(0, 0, profile.width(), profile.height()));
        root->setProperty("stretch", profileStretch);
        break;
    case SceneType::MonitorSplitTrack:
        m_view->setSource(QUrl(QStringLiteral("qrc:/qt/qml/org/kde/kdenlive/MonitorSplitTracks.qml")));
        root = m_view->rootObject();
        QObject::connect(root, SIGNAL(activateTrack(int)), this, SIGNAL(activateTrack(int)), Qt::UniqueConnection);
        root->setProperty("framesize", QRect(0, 0, profile.width(), profile.height()));
        root->setProperty("stretch", profileStretch);
        break;
    case SceneType::MonitorSceneSplit:
        m_view->setSource(QUrl(QStringLiteral("qrc:/qt/qml/org/kde/kdenlive/MonitorSplit.qml")));
        root = m_view->rootObject();
        break;
    case SceneType::MonitorSceneTrimming:
        m_view->setSource(QUrl(QStringLiteral("qrc:/qt/qml/org/kde/kdenlive/MonitorTrimming.qml")));
        root = m_view->rootObject();
        break;
    case SceneType::MonitorSceneAutoMask:
        m_view->setSource(QUrl(QStringLiteral("qrc:/qt/qml/org/kde/kdenlive/MonitorAutomask.qml")));
        root = m_view->rootObject();
        QObject::connect(root, SIGNAL(moveControlPoint(int, double, double)), m_monitor, SLOT(moveControlPoint(int, double, double)), Qt::UniqueConnection);
        QObject::connect(root, SIGNAL(addControlPoint(double, double, bool, bool)), m_monitor, SLOT(addControlPoint(double, double, bool, bool)),
                         Qt::UniqueConnection);
        QObject::connect(root, SIGNAL(addControlRect(double, double, double, double, bool)), m_monitor,
                         SLOT(addControlRect(double, double, double, double, bool)), Qt::UniqueConnection);
        QObject::connect(root, SIGNAL(generateMask()), m_monitor, SIGNAL(generateMask()), Qt::UniqueConnection);
        QObject::connect(root, SIGNAL(exitMaskPreview()), m_monitor, SIGNAL(disablePreviewMask()), Qt::UniqueConnection);
        root->setProperty("maskStart", m_monitor->getZoneStart());
        root->setProperty("maskEnd", m_monitor->getZoneEnd());
        break;
    case SceneType::MonitorSceneHouse:
        m_view->setSource(QUrl(QStringLiteral("qrc:/qt/qml/org/kde/kdenlive/House.qml")));
        root = m_view->rootObject();
        if (root) {
            root->setProperty("volume", KdenliveSettings::volume());
            QObject::connect(root, SIGNAL(playPause()), this, SLOT(housePlayPause()));
            QObject::connect(root, SIGNAL(seekFrame(int)), this, SLOT(houseSeek(int)));
            QObject::connect(root, SIGNAL(showProgram()), this, SLOT(houseShowProgram()));
            QObject::connect(root, SIGNAL(loopZone()), m_monitor, SLOT(slotLoopZone()));
            QObject::connect(root, SIGNAL(fullScreen()), m_monitor, SLOT(slotSwitchFullScreen()));
            QObject::connect(root, SIGNAL(changeVolume(int)), m_monitor, SLOT(slotSetVolume(int)));
            QObject::connect(root, SIGNAL(takeSeat()), this, SLOT(houseTakeSeat()), Qt::UniqueConnection);
            QObject::connect(root, SIGNAL(holdPause()), this, SLOT(houseHold()), Qt::UniqueConnection);
            QObject::connect(root, SIGNAL(dropBeat()), this, SLOT(houseDrop()), Qt::UniqueConnection);
            QObject::connect(root, SIGNAL(askCritic()), this, SLOT(houseAskCritic()), Qt::UniqueConnection);
            QObject::connect(root, SIGNAL(acceptLine(int)), this, SLOT(houseAccept(int)), Qt::UniqueConnection);
            QObject::connect(root, SIGNAL(refuseCard()), this, SLOT(houseRefuse()), Qt::UniqueConnection);
            QObject::connect(root, SIGNAL(premiere()), this, SLOT(housePremiere()), Qt::UniqueConnection);
            if (pCore->currentDoc()) {
                QObject::connect(pCore->currentDoc()->commandStack().get(), &QUndoStack::indexChanged, this, &QmlManager::houseStackChanged,
                                 Qt::UniqueConnection);
            }
            applyHouseProgram(root);
            if (duration > 0 && m_monitor->getZoneEnd() <= m_monitor->getZoneStart()) {
                m_monitor->slotSetZone(QPoint(0, duration));
            }
        }
        break;
    default:
        if (id == Kdenlive::ClipMonitor) {
            m_view->setSource(QUrl(QStringLiteral("qrc:/qt/qml/org/kde/kdenlive/ClipMonitor.qml")));
        } else {
            m_view->setSource(QUrl(QStringLiteral("qrc:/qt/qml/org/kde/kdenlive/ProjectMonitor.qml")));
        }
        root = m_view->rootObject();
        break;
    }
    if (!root) {
        m_sceneType = SceneType::MonitorSceneNone;
        return false;
    }
    if (duration >= 0) {
        root->setProperty("duration", duration);
    }
    return true;
}

void QmlManager::applyHouseProgram(QQuickItem *root)
{
    if (!root || m_sceneType != SceneType::MonitorSceneHouse || !pCore || !pCore->currentDoc()) {
        return;
    }
    const auto houseGuides = pCore->currentDoc()->getGuideModel(pCore->currentTimelineId());
    if (houseGuides && houseGuides->getAllMarkers().isEmpty()) {
        const QJsonArray stored = QJsonDocument::fromJson(pCore->currentDoc()->getDocumentProperty(QStringLiteral("guides")).toUtf8()).array();
        QJsonArray loaded;
        for (const QJsonValue &value : stored) {
            QJsonObject guide = value.toObject();
            if (!guide.contains(QStringLiteral("pos")) && guide.contains(QStringLiteral("frame"))) {
                guide.insert(QStringLiteral("pos"), guide.value(QStringLiteral("frame")));
            }
            if (guide.contains(QStringLiteral("pos"))) {
                loaded.append(guide);
            }
        }
        if (!loaded.isEmpty()) {
            houseGuides->importFromJson(QString::fromUtf8(QJsonDocument(loaded).toJson(QJsonDocument::Compact)), true, false);
        }
    }
    const QString raw = pCore->currentDoc()->getDocumentProperty(QStringLiteral("pixelcut_brief"));
    const QJsonObject brief = QJsonDocument::fromJson(raw.toUtf8()).object();
    if (!brief.isEmpty()) {
        root->setProperty("programTitle", brief.value(QStringLiteral("title")).toString());
        root->setProperty("programTone", brief.value(QStringLiteral("tone")).toString());
        const double seconds = brief.value(QStringLiteral("target_seconds")).toDouble();
        if (seconds > 0) {
            root->setProperty("programLength", QString(QString::number(seconds) + QStringLiteral(" seconds")));
        }
    }
    QStringList acts;
    const auto guides = pCore->currentDoc()->getGuideModel(pCore->currentTimelineId());
    if (guides) {
        const QList<CommentedTime> markers = guides->getAllMarkers();
        for (const CommentedTime &marker : markers) {
            const QString timecode = pCore->timecode().getTimecode(marker.time());
            acts.append(marker.comment() + QLatin1Char(' ') + timecode);
        }
    }
    root->setProperty("programActs", acts.join(QStringLiteral("   ·   ")));
    const QString floorRaw = pCore->currentDoc()->getDocumentProperty(QStringLiteral("pixelcut_floor"));
    const QJsonArray scraps = QJsonDocument::fromJson(floorRaw.toUtf8()).object().value(QStringLiteral("scraps")).toArray();
    QStringList floorLines;
    for (const QJsonValue &scrap : scraps) {
        const QJsonObject obj = scrap.toObject();
        const double inSec = obj.value(QStringLiteral("in_sec")).toDouble();
        const double outSec = obj.value(QStringLiteral("out_sec")).toDouble();
        if (outSec <= inSec) {
            continue;
        }
        floorLines.append(QString(QString::number(inSec, 'f', 1) + QStringLiteral(" – ") + QString::number(outSec, 'f', 1)));
    }
    root->setProperty("floorCard", floorLines.join(QStringLiteral("   ·   ")));
    const QString cardRaw = pCore->currentDoc()->getDocumentProperty(QStringLiteral("pixelcut_critic"));
    const QJsonObject card = QJsonDocument::fromJson(cardRaw.toUtf8()).object();
    const QJsonArray lines = card.value(QStringLiteral("lines")).toArray();
    QStringList shown;
    for (const QJsonValue &line : lines) {
        const QJsonObject obj = line.toObject();
        const QString reason = obj.value(QStringLiteral("because")).toString();
        shown.append(obj.value(QStringLiteral("action")).toString() + QLatin1Char(' ') + obj.value(QStringLiteral("guide")).toString()
                     + (reason.isEmpty() ? QString() : QStringLiteral(" — ") + reason));
    }
    root->setProperty("lines", card.value(QStringLiteral("pending")).toBool() ? shown : QStringList());
    shown.clear();
    if (card.value(QStringLiteral("out")).toBool()) {
        shown.append(QStringLiteral("The critic is out."));
    } else if (card.contains(QStringLiteral("lines")) && lines.isEmpty()) {
        shown.append(QStringLiteral("Nothing on the card."));
    }
    const QString premiere = card.value(QStringLiteral("premiere")).toString();
    if (!premiere.isEmpty()) {
        shown.append(premiere);
    }
    root->setProperty("criticCard", shown.join(QLatin1Char('\n')));
}

void QmlManager::houseMessage(const QString &message)
{
    if (m_sceneType == SceneType::MonitorSceneHouse) {
        setProperty(QStringLiteral("statusMessage"), message);
    }
}

void QmlManager::houseTakeSeat()
{
    m_monitor->slotPlayZone(true);
    houseMessage(m_monitor->isPlaying() ? QString() : QStringLiteral("Select a playable zone first."));
}

void QmlManager::housePlayPause()
{
    if (!m_monitor->isPlaying() && m_monitor->position() >= m_view->duration()) {
        m_monitor->slotSeek(0);
    }
    m_monitor->slotPlay();
}

void QmlManager::houseSeek(int frame)
{
    m_monitor->pause();
    m_monitor->slotSeek(qBound(0, frame, qMax(0, m_view->duration())));
    setProperty(QStringLiteral("lightsDown"), true);
}

void QmlManager::houseShowProgram()
{
    m_monitor->pause();
    applyHouseProgram(m_view->rootObject());
    setProperty(QStringLiteral("lightsDown"), false);
}

void QmlManager::houseHold()
{
    m_monitor->pause();
    houseMessage(HouseActions::holdPause(m_monitor) ? QStringLiteral("Pause extended.") : QStringLiteral("No extra frames available at this position."));
    applyHouseProgram(m_view->rootObject());
}

void QmlManager::houseStackChanged()
{
    if (m_sceneType == SceneType::MonitorSceneHouse && m_view) {
        applyHouseProgram(m_view->rootObject());
    }
}

void QmlManager::houseDrop()
{
    m_monitor->pause();
    houseMessage(HouseActions::dropBeat(m_monitor) ? QStringLiteral("Beat removed. Undo restores it.") : QStringLiteral("Select an unlocked, isolated beat."));
    applyHouseProgram(m_view->rootObject());
}

void QmlManager::houseAskCritic()
{
    if (auto *root = m_view->rootObject()) {
        root->setProperty("criticCard", QStringLiteral("The critic is reading."));
    }
    HouseActions::askCritic(m_monitor);
    applyHouseProgram(m_view->rootObject());
}

void QmlManager::houseAccept(int index)
{
    m_monitor->pause();
    houseMessage(HouseActions::acceptLine(index) ? QStringLiteral("Note applied.") : QStringLiteral("This note no longer matches the cut."));
    applyHouseProgram(m_view->rootObject());
}

void QmlManager::houseRefuse()
{
    houseMessage(HouseActions::refuseCard() ? QStringLiteral("Card refused.") : QStringLiteral("No pending card."));
    applyHouseProgram(m_view->rootObject());
}

void QmlManager::housePremiere()
{
    HouseActions::premiere();
    applyHouseProgram(m_view->rootObject());
}

void QmlManager::effectPolygonChanged()
{
    if (!m_view->rootObject()) {
        return;
    }
    const QVariantList points = m_view->rootObject()->property("centerPoints").toList();
    Q_EMIT effectPointsChanged(points);
}

void QmlManager::effectRotoChanged(const QVariant &pts, const QVariant &centers)
{
    if (!m_view->rootObject()) {
        return;
    }
    QVariantList points = pts.toList();
    QVariantList controlPoints = centers.toList();
    if (2 * points.size() != controlPoints.size()) {
        // Mismatch, abort
        return;
    }
    // rotoscoping effect needs a list of
    QVariantList mix;
    mix.reserve(points.count());
    for (int i = 0; i < points.count(); i++) {
        mix << controlPoints.at(2 * i);
        mix << points.at(i);
        mix << controlPoints.at(2 * i + 1);
    }
    Q_EMIT effectPointsChanged(mix);
}
