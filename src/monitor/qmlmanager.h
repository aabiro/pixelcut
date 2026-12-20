/*
    SPDX-FileCopyrightText: 2016 Jean-Baptiste Mardelle <jb@kdenlive.org>
    This file is part of Kdenlive. See www.kdenlive.org.

    SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
*/

#pragma once

#include "definitions.h"

class QQuickItem;
class QQuickWidget;
class Monitor;
class VideoWidget;

/** @class QmlManager
    @brief Manages all Qml monitor overlays
    @author Jean-Baptiste Mardelle
 */
class QmlManager : public QObject
{
    Q_OBJECT

public:
    explicit QmlManager(VideoWidget *view, Monitor *monitor);

    /** @brief return current active scene type */
    SceneType::MonitorSceneType sceneType() const;
    /** @brief Set a property on the root item */
    void setProperty(const QString &name, const QVariant &value);
    /** @brief Load a monitor scene */
    bool setScene(Kdenlive::MonitorId id, SceneType::MonitorSceneType type, QSize profile, double profileStretch, int duration);
    /** @brief reset stored scene type */
    void clearSceneType();

private:
    VideoWidget *m_view;
    Monitor *m_monitor;
    SceneType::MonitorSceneType m_sceneType;
    bool m_sceneChangeBlocked{false};
    void houseMessage(const QString &message);

public Q_SLOTS:
    void blockSceneChange(bool block);

    /** Fill the program card from the brief and critic stored on the project. */
    void applyHouseProgram(QQuickItem *root);

private Q_SLOTS:
    void effectPolygonChanged();
    void effectRotoChanged(const QVariant&,const QVariant&);
    /** Play the locked zone. The house calls this when you take your seat. */
    void houseTakeSeat();
    void housePlayPause();
    void houseSeek(int frame);
    void houseShowProgram();
    void houseHold();
    void houseStackChanged();
    void houseDrop();
    void houseAskCritic();
    void houseAccept(int index);
    void houseRefuse();
    void housePremiere();

Q_SIGNALS:
    void effectPointsChanged(const QVariantList &);
    void activateTrack(int);
};
