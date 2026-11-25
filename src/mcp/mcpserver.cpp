/*
    SPDX-FileCopyrightText: 2026 PixelEnhance Labs
    SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
*/

#include "mcpserver.hpp"
#include "core.h"
#include "doc/kdenlivedoc.h"
#include <config-kdenlive.h>

#include <QCoreApplication>
#include <QDateTime>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QJsonDocument>
#include <QJsonParseError>
#include <QRandomGenerator>
#include <QStandardPaths>
#include <QUrl>

#ifdef Q_OS_UNIX
#include <sys/stat.h>
#include <unistd.h>
#endif

namespace PixelCutMcp {

McpServer::McpServer(QString mode, QString customSocketPath, QObject *parent)
    : QObject(parent)
    , m_mode(std::move(mode))
    , m_socketPath(std::move(customSocketPath))
    , m_authToken(generateHexToken(32))
    , m_dispatcher(new McpDispatcher(m_mode, this))
{
    connect(m_dispatcher, &McpDispatcher::notificationReady, this, &McpServer::broadcastNotification);
}

McpServer::~McpServer()
{
    stop();
}

QString McpServer::generateHexToken(int bytes)
{
    QByteArray raw;
    raw.resize(bytes);
    auto *rng = QRandomGenerator::system();
    for (int i = 0; i < bytes; i += 4) {
        const quint32 v = rng->generate();
        for (int j = 0; j < 4 && (i + j) < bytes; ++j) {
            raw[i + j] = static_cast<char>((v >> (j * 8)) & 0xFF);
        }
    }
    return QString::fromLatin1(raw.toHex());
}

bool McpServer::constantTimeEquals(const QByteArray &a, const QByteArray &b)
{
    if (a.size() != b.size()) {
        return false;
    }
    unsigned char diff = 0;
    for (int i = 0; i < a.size(); ++i) {
        diff |= static_cast<unsigned char>(a.at(i) ^ b.at(i));
    }
    return diff == 0;
}

bool McpServer::start()
{
    if (m_socketPath.isEmpty()) {
#ifdef Q_OS_WIN
        m_socketPath = QStringLiteral("%1-mcp-%2").arg(QStringLiteral(PIXELCUT_BRAND_SLUG)).arg(QCoreApplication::applicationPid());
#else
        QString runtimeDir = qEnvironmentVariable("XDG_RUNTIME_DIR");
        if (runtimeDir.isEmpty()) {
            runtimeDir = QDir::tempPath() + QStringLiteral("/%1-%2").arg(QStringLiteral(PIXELCUT_BRAND_SLUG)).arg(static_cast<qulonglong>(getuid()));
        } else {
            runtimeDir += QStringLiteral("/%1").arg(QStringLiteral(PIXELCUT_BRAND_SLUG));
        }
        QDir().mkpath(runtimeDir);
        ::chmod(runtimeDir.toLocal8Bit().constData(), 0700);
        m_socketPath = runtimeDir + QStringLiteral("/mcp-%1.sock").arg(QCoreApplication::applicationPid());
#endif
    } else {
#ifdef Q_OS_UNIX
        QDir().mkpath(QFileInfo(m_socketPath).absolutePath());
#endif
    }

    QLocalServer::removeServer(m_socketPath);
    m_server.setSocketOptions(QLocalServer::UserAccessOption);
    if (!m_server.listen(m_socketPath)) {
        qWarning() << "PixelCut McpServer failed to listen on" << m_socketPath << ":" << m_server.errorString();
        return false;
    }

#ifdef Q_OS_UNIX
    ::chmod(m_socketPath.toLocal8Bit().constData(), 0600);
#endif

    connect(&m_server, &QLocalServer::newConnection, this, &McpServer::onNewConnection);
    writeDiscoveryRecord();
    return true;
}

void McpServer::stop()
{
    removeDiscoveryRecord();
    for (auto it = m_buffers.begin(); it != m_buffers.end(); ++it) {
        if (it.key()) {
            it.key()->disconnectFromServer();
        }
    }
    m_buffers.clear();
    m_authenticated.clear();
    if (m_server.isListening()) {
        m_server.close();
    }
    if (!m_socketPath.isEmpty()) {
        QLocalServer::removeServer(m_socketPath);
    }
}

QJsonObject McpServer::readyHandshakeObject() const
{
    return QJsonObject{
        {QStringLiteral("mcp_ready"), true},
        {QStringLiteral("brand"), QStringLiteral(PIXELCUT_BRAND_SLUG)},
        {QStringLiteral("version"), QStringLiteral(KDENLIVE_VERSION)},
        {QStringLiteral("pid"), static_cast<qint64>(QCoreApplication::applicationPid())},
        {QStringLiteral("mode"), m_mode},
        {QStringLiteral("socket"), m_server.fullServerName().isEmpty() ? m_socketPath : m_server.fullServerName()},
        {QStringLiteral("token"), m_authToken},
        {QStringLiteral("started_at"), QDateTime::currentDateTimeUtc().toString(Qt::ISODate)},
        {QStringLiteral("started_at_epoch"), QDateTime::currentSecsSinceEpoch()},
    };
}

void McpServer::writeDiscoveryRecord()
{
    QString baseDir = QStandardPaths::writableLocation(QStandardPaths::GenericDataLocation);
    if (baseDir.isEmpty()) {
        baseDir = QDir::homePath() + QStringLiteral("/.local/share");
    }
    const QString instDir = baseDir + QStringLiteral("/%1/instances").arg(QStringLiteral(PIXELCUT_BRAND_SLUG));
    QDir().mkpath(instDir);
#ifdef Q_OS_UNIX
    ::chmod(instDir.toLocal8Bit().constData(), 0700);
#endif
    m_discoveryFilePath = instDir + QStringLiteral("/%1.json").arg(QCoreApplication::applicationPid());
    QJsonObject rec = readyHandshakeObject();
    rec.insert(QStringLiteral("project_path"), (pCore && pCore->currentDoc()) ? pCore->currentDoc()->url().toLocalFile() : QString());

    const QString tmpPath = m_discoveryFilePath + QStringLiteral(".tmp");
    QFile f(tmpPath);
    if (f.open(QIODevice::WriteOnly | QIODevice::Truncate)) {
        f.write(QJsonDocument(rec).toJson(QJsonDocument::Indented));
        f.close();
#ifdef Q_OS_UNIX
        ::chmod(tmpPath.toLocal8Bit().constData(), 0600);
#endif
        QFile::remove(m_discoveryFilePath);
        QFile::rename(tmpPath, m_discoveryFilePath);
    }
}

void McpServer::removeDiscoveryRecord()
{
    if (!m_discoveryFilePath.isEmpty()) {
        QFile::remove(m_discoveryFilePath);
        m_discoveryFilePath.clear();
    }
}

void McpServer::onNewConnection()
{
    while (m_server.hasPendingConnections()) {
        QLocalSocket *client = m_server.nextPendingConnection();
        if (!client) {
            continue;
        }
        m_buffers.insert(client, QByteArray());
        connect(client, &QLocalSocket::readyRead, this, &McpServer::onClientReadyRead);
        connect(client, &QLocalSocket::disconnected, this, &McpServer::onClientDisconnected);
    }
}

void McpServer::onClientReadyRead()
{
    auto *client = qobject_cast<QLocalSocket *>(sender());
    if (!client) {
        return;
    }
    QByteArray &buf = m_buffers[client];
    buf.append(client->readAll());
    int nl = buf.indexOf('\n');
    while (nl >= 0) {
        const QByteArray line = buf.left(nl).trimmed();
        buf.remove(0, nl + 1);
        if (!line.isEmpty()) {
            processLine(client, line);
        }
        nl = buf.indexOf('\n');
    }
}

void McpServer::onClientDisconnected()
{
    auto *client = qobject_cast<QLocalSocket *>(sender());
    if (!client) {
        return;
    }
    m_buffers.remove(client);
    m_authenticated.remove(client);
    client->deleteLater();
}

void McpServer::sendJson(QLocalSocket *client, const QJsonObject &obj)
{
    if (!client || client->state() != QLocalSocket::ConnectedState) {
        return;
    }
    QByteArray line = QJsonDocument(obj).toJson(QJsonDocument::Compact);
    line.append('\n');
    client->write(line);
    client->flush();
}

void McpServer::broadcastNotification(const QString &method, const QJsonObject &params)
{
    QJsonObject msg{
        {QStringLiteral("jsonrpc"), QStringLiteral("2.0")},
        {QStringLiteral("method"), method},
        {QStringLiteral("params"), params},
    };
    for (QLocalSocket *client : std::as_const(m_authenticated)) {
        sendJson(client, msg);
    }
}

void McpServer::processLine(QLocalSocket *client, const QByteArray &line)
{
    QJsonParseError err;
    const QJsonDocument doc = QJsonDocument::fromJson(line, &err);
    if (err.error != QJsonParseError::NoError || !doc.isObject()) {
        sendJson(client, {
            {QStringLiteral("jsonrpc"), QStringLiteral("2.0")},
            {QStringLiteral("id"), QJsonValue::Null},
            {QStringLiteral("error"), QJsonObject{{QStringLiteral("code"), -32700}, {QStringLiteral("message"), QStringLiteral("Parse error")}}},
        });
        return;
    }

    const QJsonObject req = doc.object();
    const QJsonValue idVal = req.value(QStringLiteral("id"));
    const QString method = req.value(QStringLiteral("method")).toString();
    const QJsonObject params = req.value(QStringLiteral("params")).toObject();

    if (method == QLatin1String("auth.hello")) {
        const QByteArray provided = params.value(QStringLiteral("token")).toString().toUtf8();
        const bool valid = constantTimeEquals(provided, m_authToken.toUtf8());
        if (valid) {
            m_authenticated.insert(client);
            sendJson(client, {
                {QStringLiteral("jsonrpc"), QStringLiteral("2.0")},
                {QStringLiteral("id"), idVal},
                {QStringLiteral("result"), QJsonObject{
                    {QStringLiteral("authenticated"), true},
                    {QStringLiteral("brand"), QStringLiteral(PIXELCUT_BRAND_SLUG)},
                    {QStringLiteral("mode"), m_mode},
                }},
            });
        } else {
            sendJson(client, {
                {QStringLiteral("jsonrpc"), QStringLiteral("2.0")},
                {QStringLiteral("id"), idVal},
                {QStringLiteral("error"), QJsonObject{{QStringLiteral("code"), -32001}, {QStringLiteral("message"), QStringLiteral("Invalid authentication token")}}},
            });
        }
        return;
    }

    if (!m_authenticated.contains(client)) {
        sendJson(client, {
            {QStringLiteral("jsonrpc"), QStringLiteral("2.0")},
            {QStringLiteral("id"), idVal},
            {QStringLiteral("error"), QJsonObject{{QStringLiteral("code"), -32001}, {QStringLiteral("message"), QStringLiteral("Authentication required: send auth.hello first")}}},
        });
        return;
    }

    const RpcResult res = m_dispatcher->dispatch(method, params);
    if (res.ok) {
        sendJson(client, {
            {QStringLiteral("jsonrpc"), QStringLiteral("2.0")},
            {QStringLiteral("id"), idVal},
            {QStringLiteral("result"), res.result},
        });
    } else {
        sendJson(client, {
            {QStringLiteral("jsonrpc"), QStringLiteral("2.0")},
            {QStringLiteral("id"), idVal},
            {QStringLiteral("error"), QJsonObject{{QStringLiteral("code"), res.errorCode}, {QStringLiteral("message"), res.errorMessage}}},
        });
    }
}

} // namespace PixelCutMcp
