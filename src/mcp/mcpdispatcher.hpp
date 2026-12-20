/*
    SPDX-FileCopyrightText: 2026 PixelEnhance Labs
    SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
*/

#pragma once

#include <QJsonObject>
#include <QObject>
#include <QString>
#include <memory>

class TimelineItemModel;

namespace PixelCutMcp {

struct RpcResult
{
    bool ok{true};
    QJsonObject result;
    int errorCode{0};
    QString errorMessage;

    static RpcResult success(const QJsonObject &obj)
    {
        RpcResult r;
        r.ok = true;
        r.result = obj;
        return r;
    }

    static RpcResult failure(int code, const QString &msg)
    {
        RpcResult r;
        r.ok = false;
        r.errorCode = code;
        r.errorMessage = msg;
        return r;
    }
};

/**
 * @brief Main-thread JSON-RPC 2.0 dispatcher driving Kdenlive's live C++ domain models.
 */
class McpDispatcher : public QObject
{
    Q_OBJECT
public:
    explicit McpDispatcher(QString mode, QObject *parent = nullptr);
    ~McpDispatcher() override = default;

    /** @brief Dispatch a single RPC method on the Qt main/GUI thread. */
    RpcResult dispatch(const QString &method, const QJsonObject &params);

    /** @brief Ensure a valid headless KdenliveDoc + TimelineItemModel exists when running --mcp-daemon without a file. */
    bool ensureHeadlessProject(const QString &profileId = QString());

Q_SIGNALS:
    void notificationReady(const QString &method, const QJsonObject &params);

private:
    RpcResult dispatchOnMainThread(const QString &method, const QJsonObject &params);

    std::shared_ptr<TimelineItemModel> activeTimeline() const;
    double currentFps() const;
    int toFrames(const QJsonObject &params, const QString &secKey, const QString &frameKey, int defaultFrames = 0) const;
    int resolveTrackId(const std::shared_ptr<TimelineItemModel> &tl, const QJsonValue &trackVal, bool audioFallback = false) const;

    // Domain handlers
    RpcResult handleEditorStatus();
    RpcResult handleEditorUndo(const QJsonObject &params);
    RpcResult handleEditorRedo(const QJsonObject &params);
    RpcResult handleEditorHistory();
    RpcResult handleTransactionExecute(const QJsonObject &params);

    RpcResult handleProjectState();
    RpcResult handleProjectNew(const QJsonObject &params);
    RpcResult handleProjectOpen(const QJsonObject &params);
    RpcResult handleProjectSave(const QJsonObject &params);
    RpcResult handleProjectSetProfile(const QJsonObject &params);
    RpcResult handleProjectSetFloor(const QJsonObject &params);
    RpcResult handleProjectOtioExport(const QJsonObject &params);

    RpcResult handleBinImportMedia(const QJsonObject &params);
    RpcResult handleBinList();
    RpcResult handleBinCreateFolder(const QJsonObject &params);
    RpcResult handleBinCreateColorClip(const QJsonObject &params);
    RpcResult handleBinDelete(const QJsonObject &params);

    RpcResult handleTrackAdd(const QJsonObject &params);
    RpcResult handleTrackRemove(const QJsonObject &params);
    RpcResult handleTrackConfigure(const QJsonObject &params);

    RpcResult handleTimelineActive();
    RpcResult handleClipInsert(const QJsonObject &params);
    RpcResult handleClipMove(const QJsonObject &params);
    RpcResult handleClipTrim(const QJsonObject &params);
    RpcResult handleClipSplit(const QJsonObject &params);
    RpcResult handleClipDelete(const QJsonObject &params);
    RpcResult handleClipSetSpeed(const QJsonObject &params);
    RpcResult handleClipGroup(const QJsonObject &params);
    RpcResult handleTimelineGapEdit(const QJsonObject &params);
    RpcResult handleTimelineSetZone(const QJsonObject &params);
    RpcResult handleTimelineSeek(const QJsonObject &params);

    RpcResult handleCatalogSearchEffects(const QJsonObject &params);
    RpcResult handleCatalogGetEffectSchema(const QJsonObject &params);
    RpcResult handleCatalogSearchTransitions(const QJsonObject &params);
    RpcResult handleCatalogRenderPresets();

    RpcResult handleEffectAdd(const QJsonObject &params);
    RpcResult handleEffectUpdate(const QJsonObject &params);
    RpcResult handleEffectRemove(const QJsonObject &params);
    RpcResult handleEffectApplyStyleRecipe(const QJsonObject &params);
    RpcResult handleFadeApply(const QJsonObject &params);

    RpcResult handleMixCreate(const QJsonObject &params);
    RpcResult handleMixRemove(const QJsonObject &params);
    RpcResult handleCompositionAdd(const QJsonObject &params);

    RpcResult handleTitleCreate(const QJsonObject &params);
    RpcResult handleSubtitleEdit(const QJsonObject &params);
    RpcResult handleGuideManage(const QJsonObject &params);
    RpcResult handleMarkerManage(const QJsonObject &params);

    RpcResult handlePreviewFrame(const QJsonObject &params);
    RpcResult handleRenderStart(const QJsonObject &params);

    QString m_mode;
};

} // namespace PixelCutMcp
