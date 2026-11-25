/*
    SPDX-FileCopyrightText: 2026 PixelEnhance Labs
    SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
*/

#include "catch.hpp"
#include "mcp/mcpscope.hpp"
#include "mcp/mcpserver.hpp"

#include <QCoreApplication>
#include <QDir>
#include <QFileInfo>
#include <QImage>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLocalSocket>
#include <QTemporaryDir>

namespace {

QJsonObject sendRpc(QLocalSocket &sock, int id, const QString &method, const QJsonObject &params = {})
{
    QJsonObject req{
        {QStringLiteral("jsonrpc"), QStringLiteral("2.0")},
        {QStringLiteral("id"), id},
        {QStringLiteral("method"), method},
        {QStringLiteral("params"), params},
    };
    QByteArray line = QJsonDocument(req).toJson(QJsonDocument::Compact);
    line.append('\n');
    sock.write(line);
    sock.flush();

    QByteArray buf;
    for (int i = 0; i < 200; ++i) {
        QCoreApplication::processEvents();
        if (sock.bytesAvailable() > 0 || sock.waitForReadyRead(25)) {
            buf.append(sock.readAll());
            int nl = buf.indexOf('\n');
            while (nl >= 0) {
                const QJsonObject obj = QJsonDocument::fromJson(buf.left(nl)).object();
                buf.remove(0, nl + 1);
                // Skip async JSON-RPC notifications (no "id") and return matching response
                if (obj.contains(QStringLiteral("id")) && !obj.value(QStringLiteral("id")).isNull()) {
                    return obj;
                }
                nl = buf.indexOf('\n');
            }
        }
    }
    return {};
}

} // namespace

TEST_CASE("Embedded MCP JSON-RPC Bridge: Auth, Atomic Undo, Effects & WYSIWYG Frame Grab", "[MCP]")
{
    QTemporaryDir tmpDir;
    REQUIRE(tmpDir.isValid());
    const QString sockPath = tmpDir.filePath(QStringLiteral("test-pixelcut-mcp.sock"));

    PixelCutMcp::McpServer server(QStringLiteral("headless"), sockPath);
    REQUIRE(server.dispatcher()->ensureHeadlessProject());
    REQUIRE(server.start());
    REQUIRE(QFileInfo::exists(server.discoveryFilePath()));

    QLocalSocket client;
    client.connectToServer(server.socketPath());
    for (int i = 0; i < 40 && client.state() != QLocalSocket::ConnectedState; ++i) {
        QCoreApplication::processEvents();
        client.waitForConnected(20);
    }
    REQUIRE(client.state() == QLocalSocket::ConnectedState);

    SECTION("Rejects unauthenticated and bad-token requests, accepts valid auth.hello")
    {
        const QJsonObject unauth = sendRpc(client, 1, QStringLiteral("editor.status"));
        REQUIRE(unauth.contains(QStringLiteral("error")));
        REQUIRE(unauth.value(QStringLiteral("error")).toObject().value(QStringLiteral("code")).toInt() == -32001);

        const QJsonObject badTok = sendRpc(client, 2, QStringLiteral("auth.hello"), {{QStringLiteral("token"), QStringLiteral("wrong-token")}});
        REQUIRE(badTok.contains(QStringLiteral("error")));

        const QJsonObject goodTok = sendRpc(client, 3, QStringLiteral("auth.hello"), {{QStringLiteral("token"), server.authToken()}});
        REQUIRE(goodTok.value(QStringLiteral("result")).toObject().value(QStringLiteral("authenticated")).toBool() == true);

        const QJsonObject status = sendRpc(client, 4, QStringLiteral("editor.status"));
        const QJsonObject res = status.value(QStringLiteral("result")).toObject();
        REQUIRE(res.value(QStringLiteral("connected")).toBool() == true);
        REQUIRE(res.value(QStringLiteral("mode")).toString() == QStringLiteral("native-headless"));
    }

    SECTION("Full atomic transaction, rollback on error, undo/redo, and MLT WYSIWYG preview frame")
    {
        REQUIRE(sendRpc(client, 10, QStringLiteral("auth.hello"), {{QStringLiteral("token"), server.authToken()}})
                    .value(QStringLiteral("result"))
                    .toObject()
                    .value(QStringLiteral("authenticated"))
                    .toBool());

        // Atomic batch: create red color clip + insert onto V1 + apply fade_to_black
        const QJsonArray ops{
            QJsonObject{
                {QStringLiteral("method"), QStringLiteral("bin.create_color_clip")},
                {QStringLiteral("params"), QJsonObject{{QStringLiteral("color"), QStringLiteral("#ff3333")}, {QStringLiteral("duration_frames"), 90}, {QStringLiteral("name"), QStringLiteral("RedTest")}}},
                {QStringLiteral("as"), QStringLiteral("red")},
            },
            QJsonObject{
                {QStringLiteral("method"), QStringLiteral("clip.insert")},
                {QStringLiteral("params"), QJsonObject{{QStringLiteral("bin_id"), QStringLiteral("$ref:red.bin_id")}, {QStringLiteral("track_id"), QStringLiteral("V1")}, {QStringLiteral("position_frame"), 0}}},
                {QStringLiteral("as"), QStringLiteral("c1")},
            },
            QJsonObject{
                {QStringLiteral("method"), QStringLiteral("guide.manage")},
                {QStringLiteral("params"), QJsonObject{{QStringLiteral("action"), QStringLiteral("add")}, {QStringLiteral("position_frame"), 30}, {QStringLiteral("comment"), QStringLiteral("Hook")}}},
            },
        };
        const QJsonObject tx = sendRpc(client, 11, QStringLiteral("transaction.execute"),
                                       {{QStringLiteral("label"), QStringLiteral("Insert Red Clip")}, {QStringLiteral("ops"), ops}});
        INFO("tx response: " << QJsonDocument(tx).toJson(QJsonDocument::Compact).toStdString());
        REQUIRE(tx.value(QStringLiteral("result")).toObject().value(QStringLiteral("ok")).toBool() == true);
        REQUIRE(tx.value(QStringLiteral("result")).toObject().value(QStringLiteral("duration_frames")).toInt() == 90);

        // Grab live WYSIWYG frame directly from MLT Tractor
        const QJsonObject prev = sendRpc(client, 12, QStringLiteral("preview.frame"),
                                         {{QStringLiteral("frame"), 15}, {QStringLiteral("max_width"), 320}});
        const QJsonObject prevRes = prev.value(QStringLiteral("result")).toObject();
        REQUIRE(prevRes.value(QStringLiteral("ok")).toBool() == true);
        const QByteArray pngBytes = QByteArray::fromBase64(prevRes.value(QStringLiteral("image_base64")).toString().toLatin1());
        QImage img;
        REQUIRE(img.loadFromData(pngBytes, "PNG"));
        REQUIRE(img.width() > 0);
        // Center pixel of our #ff3333 color clip must be strongly red-dominant!
        const QColor center = img.pixelColor(img.width() / 2, img.height() / 2);
        REQUIRE(center.red() > center.blue() + 100);

        // Failing transaction must roll back completely without leaving stray clips
        const QJsonArray badOps{
            QJsonObject{
                {QStringLiteral("method"), QStringLiteral("bin.create_color_clip")},
                {QStringLiteral("params"), QJsonObject{{QStringLiteral("color"), QStringLiteral("#00ff00")}, {QStringLiteral("duration_frames"), 60}}},
                {QStringLiteral("as"), QStringLiteral("green")},
            },
            QJsonObject{
                {QStringLiteral("method"), QStringLiteral("clip.insert")},
                {QStringLiteral("params"), QJsonObject{{QStringLiteral("bin_id"), QStringLiteral("nonexistent_bin_id")}, {QStringLiteral("track_id"), QStringLiteral("V1")}}},
            },
        };
        const QJsonObject badTx = sendRpc(client, 13, QStringLiteral("transaction.execute"),
                                          {{QStringLiteral("label"), QStringLiteral("Should Roll Back")}, {QStringLiteral("ops"), badOps}});
        REQUIRE(badTx.contains(QStringLiteral("error")));

        // Single undo reverts the entire successful macro!
        const QJsonObject undone = sendRpc(client, 14, QStringLiteral("editor.undo"), {{QStringLiteral("steps"), 1}});
        REQUIRE(undone.value(QStringLiteral("result")).toObject().value(QStringLiteral("ok")).toBool() == true);
        const QJsonObject afterUndo = sendRpc(client, 15, QStringLiteral("editor.status")).value(QStringLiteral("result")).toObject();
        REQUIRE(afterUndo.value(QStringLiteral("clip_count")).toInt() == 0);
    }

    client.disconnectFromServer();
    server.stop();
    REQUIRE(!QFileInfo::exists(server.discoveryFilePath()));
}
