/*
    SPDX-FileCopyrightText: 2026 PixelEnhance Labs
    SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
*/

#pragma once

#include "mcpdispatcher.hpp"

#include <QHash>
#include <QJsonObject>
#include <QLocalServer>
#include <QLocalSocket>
#include <QObject>
#include <QSet>
#include <QString>

namespace PixelCutMcp {

/**
 * @brief Embedded cross-platform QLocalServer speaking newline-delimited JSON-RPC 2.0.
 *
 * Enforces:
 * - User-only socket permissions (0600 inside 0700 runtime directory on POSIX; UserAccessOption on Windows)
 * - Mandatory 256-bit random session token checked via constant-time comparison on `auth.hello`
 * - Instance discovery JSON record at ~/.local/share/<brand>/instances/<pid>.json (cleaned up on exit)
 */
class McpServer : public QObject
{
    Q_OBJECT
public:
    explicit McpServer(QString mode, QString customSocketPath = QString(), QObject *parent = nullptr);
    ~McpServer() override;

    bool start();
    void stop();

    QString socketPath() const { return m_socketPath; }
    QString authToken() const { return m_authToken; }
    QString mode() const { return m_mode; }
    QString discoveryFilePath() const { return m_discoveryFilePath; }
    McpDispatcher *dispatcher() const { return m_dispatcher; }

    QJsonObject readyHandshakeObject() const;

public Q_SLOTS:
    void broadcastNotification(const QString &method, const QJsonObject &params);

private Q_SLOTS:
    void onNewConnection();
    void onClientReadyRead();
    void onClientDisconnected();

private:
    void processLine(QLocalSocket *client, const QByteArray &line);
    void sendJson(QLocalSocket *client, const QJsonObject &obj);
    void writeDiscoveryRecord();
    void removeDiscoveryRecord();
    static QString generateHexToken(int bytes = 32);
    static bool constantTimeEquals(const QByteArray &a, const QByteArray &b);

    QString m_mode;
    QString m_socketPath;
    QString m_authToken;
    QString m_discoveryFilePath;
    QLocalServer m_server;
    McpDispatcher *m_dispatcher{nullptr};
    QHash<QLocalSocket *, QByteArray> m_buffers;
    QSet<QLocalSocket *> m_authenticated;
};

} // namespace PixelCutMcp
