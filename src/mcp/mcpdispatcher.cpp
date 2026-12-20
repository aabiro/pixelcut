/*
    SPDX-FileCopyrightText: 2026 PixelEnhance Labs
    SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
*/

#include "mcpdispatcher.hpp"
#include "mcpscope.hpp"

#include "assets/model/assetparametermodel.hpp"
#include "bin/clipcreator.hpp"
#include "bin/model/markerlistmodel.hpp"
#include "bin/model/subtitlemodel.hpp"
#include "bin/projectclip.h"
#include "bin/projectfolder.h"
#include "bin/projectitemmodel.h"
#include "core.h"
#include "doc/docundostack.hpp"
#include "doc/kdenlivedoc.h"
#include "effects/effectsrepository.hpp"
#include "effects/effectstack/model/effectitemmodel.hpp"
#include "effects/effectstack/model/effectstackmodel.hpp"
#include "kdenlivesettings.h"
#include "otio/otioexport.h"
#include "profiles/profilemodel.hpp"
#include "profiles/profilerepository.hpp"
#include "project/projectmanager.h"
#include "render/renderrequest.h"
#include "renderpresets/renderpresetmodel.hpp"
#include "renderpresets/renderpresetrepository.hpp"
#include "timeline2/model/timelinefunctions.hpp"
#include "timeline2/model/timelineitemmodel.hpp"
#include "transitions/transitionsrepository.hpp"
#include <config-kdenlive.h>

#include <QBuffer>
#include <QCoreApplication>
#include <QDomDocument>
#include <QFileInfo>
#include <QImage>
#include <QJsonArray>
#include <QJsonDocument>
#include <QMetaObject>
#include <QProcess>
#include <QThread>
#include <QUndoGroup>
#include <QUrl>
#include <cmath>
#include <mlt++/Mlt.h>

namespace PixelCutMcp {

namespace {

constexpr int kErrInvalidParams = -32602;
constexpr int kErrMethodNotFound = -32601;
constexpr int kErrInternal = -32000;

QJsonValue substituteRefs(const QJsonValue &val, const QHash<QString, QJsonObject> &refs)
{
    if (val.isString()) {
        const QString s = val.toString();
        if (s.startsWith(QStringLiteral("$ref:"))) {
            const QString expr = s.mid(5);
            const int dot = expr.indexOf(QLatin1Char('.'));
            if (dot > 0) {
                const QString alias = expr.left(dot);
                const QString field = expr.mid(dot + 1);
                if (refs.contains(alias)) {
                    return refs.value(alias).value(field);
                }
            }
        }
        return val;
    }
    if (val.isObject()) {
        QJsonObject out;
        const QJsonObject in = val.toObject();
        for (auto it = in.begin(); it != in.end(); ++it) {
            out.insert(it.key(), substituteRefs(it.value(), refs));
        }
        return out;
    }
    if (val.isArray()) {
        QJsonArray out;
        for (const auto &el : val.toArray()) {
            out.append(substituteRefs(el, refs));
        }
        return out;
    }
    return val;
}

QJsonObject domEffectToSchema(const QString &assetId, const QString &name, const QString &desc, const QDomElement &xml)
{
    QJsonObject obj;
    obj.insert(QStringLiteral("id"), assetId);
    obj.insert(QStringLiteral("mlt_tag"), xml.attribute(QStringLiteral("tag"), assetId));
    obj.insert(QStringLiteral("name"), name);
    obj.insert(QStringLiteral("description"), desc);

    QJsonArray paramsArr;
    const QDomNodeList nodes = xml.elementsByTagName(QStringLiteral("parameter"));
    for (int i = 0; i < nodes.count(); ++i) {
        const QDomElement el = nodes.at(i).toElement();
        const QString pName = el.attribute(QStringLiteral("name"));
        if (pName.isEmpty()) {
            continue;
        }
        QJsonObject p;
        p.insert(QStringLiteral("name"), pName);
        p.insert(QStringLiteral("type"), el.attribute(QStringLiteral("type"), QStringLiteral("constant")));
        if (el.hasAttribute(QStringLiteral("default"))) {
            p.insert(QStringLiteral("default"), el.attribute(QStringLiteral("default")));
        }
        if (el.hasAttribute(QStringLiteral("min"))) {
            p.insert(QStringLiteral("min"), el.attribute(QStringLiteral("min")));
        }
        if (el.hasAttribute(QStringLiteral("max"))) {
            p.insert(QStringLiteral("max"), el.attribute(QStringLiteral("max")));
        }
        paramsArr.append(p);
    }
    obj.insert(QStringLiteral("parameters"), paramsArr);
    return obj;
}

} // namespace

McpDispatcher::McpDispatcher(QString mode, QObject *parent)
    : QObject(parent)
    , m_mode(std::move(mode))
{
}

bool McpDispatcher::ensureHeadlessProject(const QString &profileId)
{
    if (!pCore || !pCore->projectManager()) {
        return false;
    }
    if (!profileId.isEmpty() && ProfileRepository::get()->profileExists(profileId)) {
        pCore->setCurrentProfile(profileId);
    }
    if (pCore->currentDoc() && pCore->projectManager()->getTimeline()) {
        return true;
    }

    pCore->projectItemModel()->clean();
    auto undoStack = std::make_shared<DocUndoStack>(nullptr);
    auto *doc = new KdenliveDoc(undoStack, {2, 2}, nullptr);
    pCore->projectManager()->testSetDocument(doc);
    pCore->projectManager()->updateTimeline(false, QString(), QString(), QDateTime::currentDateTime(), false);
    auto timeline = doc->getTimeline(doc->uuid());
    if (!timeline) {
        return false;
    }
    pCore->projectManager()->testSetActiveTimeline(timeline);
    return true;
}

RpcResult McpDispatcher::dispatch(const QString &method, const QJsonObject &params)
{
    if (QThread::currentThread() == QCoreApplication::instance()->thread()) {
        return dispatchOnMainThread(method, params);
    }
    RpcResult out;
    QMetaObject::invokeMethod(
        this,
        [this, &out, method, params]() { out = dispatchOnMainThread(method, params); },
        Qt::BlockingQueuedConnection);
    return out;
}

std::shared_ptr<TimelineItemModel> McpDispatcher::activeTimeline() const
{
    if (!pCore || !pCore->projectManager()) {
        return nullptr;
    }
    return pCore->projectManager()->getTimeline();
}

double McpDispatcher::currentFps() const
{
    const double fps = pCore ? pCore->getCurrentFps() : 30.0;
    return fps > 0.0 ? fps : 30.0;
}

int McpDispatcher::toFrames(const QJsonObject &params, const QString &secKey, const QString &frameKey, int defaultFrames) const
{
    if (params.contains(frameKey) && !params.value(frameKey).isNull()) {
        return qMax(0, params.value(frameKey).toInt());
    }
    if (params.contains(secKey) && !params.value(secKey).isNull()) {
        const double sec = params.value(secKey).toDouble();
        return qMax(0, static_cast<int>(std::llround(sec * currentFps())));
    }
    return defaultFrames;
}

int McpDispatcher::resolveTrackId(const std::shared_ptr<TimelineItemModel> &tl, const QJsonValue &trackVal, bool audioFallback) const
{
    if (!tl) {
        return -1;
    }
    if (trackVal.isDouble()) {
        const int id = trackVal.toInt(-1);
        if (tl->isTrack(id)) {
            return id;
        }
    }
    const QString tag = trackVal.toString().trimmed();
    if (!tag.isEmpty()) {
        bool okInt = false;
        const int asInt = tag.toInt(&okInt);
        if (okInt && tl->isTrack(asInt)) {
            return asInt;
        }
        const auto allIds = tl->getAllTracksIds();
        for (int tid : allIds) {
            if (tl->getTrackTagById(tid).compare(tag, Qt::CaseInsensitive) == 0 ||
                tl->getTrackFullName(tid).compare(tag, Qt::CaseInsensitive) == 0) {
                return tid;
            }
        }
    }
    const QList<int> ids = tl->getTracksIds(audioFallback);
    return ids.isEmpty() ? -1 : ids.first();
}

RpcResult McpDispatcher::dispatchOnMainThread(const QString &method, const QJsonObject &params)
{
    McpAutomationScope scope(params.value(QStringLiteral("_policy")).toString(QStringLiteral("auto_accept")));

    RpcResult res;
    if (method == QLatin1String("editor.status")) {
        res = handleEditorStatus();
    } else if (method == QLatin1String("editor.undo")) {
        res = handleEditorUndo(params);
    } else if (method == QLatin1String("editor.redo")) {
        res = handleEditorRedo(params);
    } else if (method == QLatin1String("editor.history")) {
        res = handleEditorHistory();
    } else if (method == QLatin1String("transaction.execute")) {
        res = handleTransactionExecute(params);
    } else if (method == QLatin1String("project.state")) {
        res = handleProjectState();
    } else if (method == QLatin1String("project.new")) {
        res = handleProjectNew(params);
    } else if (method == QLatin1String("project.open")) {
        res = handleProjectOpen(params);
    } else if (method == QLatin1String("project.save")) {
        res = handleProjectSave(params);
    } else if (method == QLatin1String("project.set_profile")) {
        res = handleProjectSetProfile(params);
    } else if (method == QLatin1String("project.set_floor")) {
        res = handleProjectSetFloor(params);
    } else if (method == QLatin1String("project.otio_export")) {
        res = handleProjectOtioExport(params);
    } else if (method == QLatin1String("bin.import_media")) {
        res = handleBinImportMedia(params);
    } else if (method == QLatin1String("bin.list")) {
        res = handleBinList();
    } else if (method == QLatin1String("bin.create_folder")) {
        res = handleBinCreateFolder(params);
    } else if (method == QLatin1String("bin.create_color_clip")) {
        res = handleBinCreateColorClip(params);
    } else if (method == QLatin1String("bin.delete")) {
        res = handleBinDelete(params);
    } else if (method == QLatin1String("track.add")) {
        res = handleTrackAdd(params);
    } else if (method == QLatin1String("track.remove")) {
        res = handleTrackRemove(params);
    } else if (method == QLatin1String("track.configure") || method == QLatin1String("audio.set_track_mix")) {
        res = handleTrackConfigure(params);
    } else if (method == QLatin1String("timeline.active")) {
        res = handleTimelineActive();
    } else if (method == QLatin1String("clip.insert")) {
        res = handleClipInsert(params);
    } else if (method == QLatin1String("clip.move")) {
        res = handleClipMove(params);
    } else if (method == QLatin1String("clip.trim")) {
        res = handleClipTrim(params);
    } else if (method == QLatin1String("clip.split")) {
        res = handleClipSplit(params);
    } else if (method == QLatin1String("clip.delete")) {
        res = handleClipDelete(params);
    } else if (method == QLatin1String("clip.set_speed")) {
        res = handleClipSetSpeed(params);
    } else if (method == QLatin1String("clip.group")) {
        res = handleClipGroup(params);
    } else if (method == QLatin1String("timeline.gap_edit")) {
        res = handleTimelineGapEdit(params);
    } else if (method == QLatin1String("timeline.set_zone")) {
        res = handleTimelineSetZone(params);
    } else if (method == QLatin1String("timeline.seek")) {
        res = handleTimelineSeek(params);
    } else if (method == QLatin1String("catalog.effects.search")) {
        res = handleCatalogSearchEffects(params);
    } else if (method == QLatin1String("catalog.effects.schema")) {
        res = handleCatalogGetEffectSchema(params);
    } else if (method == QLatin1String("catalog.transitions.search")) {
        res = handleCatalogSearchTransitions(params);
    } else if (method == QLatin1String("catalog.render_presets")) {
        res = handleCatalogRenderPresets();
    } else if (method == QLatin1String("effect.add")) {
        res = handleEffectAdd(params);
    } else if (method == QLatin1String("effect.update")) {
        res = handleEffectUpdate(params);
    } else if (method == QLatin1String("effect.remove")) {
        res = handleEffectRemove(params);
    } else if (method == QLatin1String("effect.apply_style_recipe")) {
        res = handleEffectApplyStyleRecipe(params);
    } else if (method == QLatin1String("fade.apply")) {
        res = handleFadeApply(params);
    } else if (method == QLatin1String("mix.create")) {
        res = handleMixCreate(params);
    } else if (method == QLatin1String("mix.remove")) {
        res = handleMixRemove(params);
    } else if (method == QLatin1String("composition.add")) {
        res = handleCompositionAdd(params);
    } else if (method == QLatin1String("title.create")) {
        res = handleTitleCreate(params);
    } else if (method == QLatin1String("subtitle.edit")) {
        res = handleSubtitleEdit(params);
    } else if (method == QLatin1String("guide.manage")) {
        res = handleGuideManage(params);
    } else if (method == QLatin1String("marker.manage")) {
        res = handleMarkerManage(params);
    } else if (method == QLatin1String("preview.frame")) {
        res = handlePreviewFrame(params);
    } else if (method == QLatin1String("render.start")) {
        res = handleRenderStart(params);
    } else {
        return RpcResult::failure(kErrMethodNotFound, QStringLiteral("Unknown MCP RPC method: %1").arg(method));
    }

    const QStringList warnings = McpAutomationScope::takeWarnings();
    if (res.ok && !warnings.isEmpty()) {
        QJsonArray wArr;
        for (const QString &w : warnings) {
            wArr.append(w);
        }
        res.result.insert(QStringLiteral("warnings"), wArr);
    }
    return res;
}

// ── Session & Transactions ─────────────────────────────────────────────────

RpcResult McpDispatcher::handleEditorStatus()
{
    auto tl = activeTimeline();
    const auto &prof = pCore->getCurrentProfile();
    QJsonObject profObj{
        {QStringLiteral("id"), pCore->getCurrentProfilePath()},
        {QStringLiteral("description"), prof ? prof->description() : QString()},
        {QStringLiteral("width"), prof ? prof->width() : 1920},
        {QStringLiteral("height"), prof ? prof->height() : 1080},
        {QStringLiteral("fps"), currentFps()},
    };
    const int durFrames = tl ? tl->duration() : 0;
    QJsonObject obj{
        {QStringLiteral("connected"), true},
        {QStringLiteral("mode"), QStringLiteral("native-%1").arg(m_mode)},
        {QStringLiteral("brand"), QStringLiteral(PIXELCUT_BRAND_SLUG)},
        {QStringLiteral("version"), QStringLiteral(KDENLIVE_VERSION)},
        {QStringLiteral("project_path"), pCore->currentDoc() ? pCore->currentDoc()->url().toLocalFile() : QString()},
        {QStringLiteral("profile"), profObj},
        {QStringLiteral("duration_frames"), durFrames},
        {QStringLiteral("duration_sec"), durFrames / currentFps()},
        {QStringLiteral("clip_count"), tl ? tl->getClipsCount() : 0},
        {QStringLiteral("track_count"), tl ? tl->getTracksCount() : 0},
        {QStringLiteral("bin_count"), static_cast<int>(pCore->projectItemModel()->getAllClipIds().size())},
        {QStringLiteral("undo_depth"), pCore->undoStack() ? pCore->undoStack()->index() : 0},
    };
    return RpcResult::success(obj);
}

RpcResult McpDispatcher::handleEditorUndo(const QJsonObject &params)
{
    auto stack = pCore->undoStack();
    if (!stack) {
        return RpcResult::failure(kErrInternal, QStringLiteral("No undo stack available."));
    }
    const int steps = qMax(1, params.value(QStringLiteral("steps")).toInt(1));
    QJsonArray undone;
    for (int i = 0; i < steps && stack->canUndo(); ++i) {
        undone.append(stack->undoText());
        stack->undo();
    }
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("undone"), undone}, {QStringLiteral("index"), stack->index()}});
}

RpcResult McpDispatcher::handleEditorRedo(const QJsonObject &params)
{
    auto stack = pCore->undoStack();
    if (!stack) {
        return RpcResult::failure(kErrInternal, QStringLiteral("No undo stack available."));
    }
    const int steps = qMax(1, params.value(QStringLiteral("steps")).toInt(1));
    QJsonArray redone;
    for (int i = 0; i < steps && stack->canRedo(); ++i) {
        redone.append(stack->redoText());
        stack->redo();
    }
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("redone"), redone}, {QStringLiteral("index"), stack->index()}});
}

RpcResult McpDispatcher::handleEditorHistory()
{
    auto stack = pCore->undoStack();
    if (!stack) {
        return RpcResult::success({{QStringLiteral("count"), 0}, {QStringLiteral("index"), 0}, {QStringLiteral("entries"), QJsonArray()}});
    }
    QJsonArray entries;
    for (int i = 0; i < stack->count(); ++i) {
        entries.append(QJsonObject{
            {QStringLiteral("index"), i + 1},
            {QStringLiteral("label"), stack->text(i)},
            {QStringLiteral("applied"), i < stack->index()},
        });
    }
    return RpcResult::success({
        {QStringLiteral("index"), stack->index()},
        {QStringLiteral("count"), stack->count()},
        {QStringLiteral("can_undo"), stack->canUndo()},
        {QStringLiteral("can_redo"), stack->canRedo()},
        {QStringLiteral("entries"), entries},
    });
}

RpcResult McpDispatcher::handleTransactionExecute(const QJsonObject &params)
{
    const QString label = params.value(QStringLiteral("label")).toString(QStringLiteral("Batch edit"));
    const QJsonArray ops = params.value(QStringLiteral("ops")).toArray();
    if (ops.isEmpty()) {
        return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("label"), label}, {QStringLiteral("results"), QJsonArray()}});
    }

    McpUndoMacro macro(pCore->undoStack(), label);
    QHash<QString, QJsonObject> savedRefs;
    QJsonArray results;

    for (int i = 0; i < ops.size(); ++i) {
        const QJsonObject op = ops.at(i).toObject();
        const QString method = op.value(QStringLiteral("method")).toString();
        if (method.isEmpty()) {
            return RpcResult::failure(kErrInvalidParams, QStringLiteral("Step %1 missing 'method'.").arg(i));
        }
        const QJsonObject opParams = substituteRefs(op.value(QStringLiteral("params")), savedRefs).toObject();
        RpcResult stepRes = dispatchOnMainThread(method, opParams);
        if (!stepRes.ok) {
            // Destructor of McpUndoMacro automatically rolls back every prior step!
            return RpcResult::failure(stepRes.errorCode, QStringLiteral("Transaction '%1' rolled back at step %2 (%3): %4")
                                                             .arg(label)
                                                             .arg(i)
                                                             .arg(method, stepRes.errorMessage));
        }
        const QString alias = op.value(QStringLiteral("as")).toString();
        if (!alias.isEmpty()) {
            savedRefs.insert(alias, stepRes.result);
        }
        results.append(QJsonObject{
            {QStringLiteral("step"), i},
            {QStringLiteral("method"), method},
            {QStringLiteral("result"), stepRes.result},
        });
    }

    macro.commit();
    auto tl = activeTimeline();
    const int dur = tl ? tl->duration() : 0;
    Q_EMIT notificationReady(QStringLiteral("timeline.changed"), {{QStringLiteral("label"), label}, {QStringLiteral("duration_frames"), dur}});
    return RpcResult::success({
        {QStringLiteral("ok"), true},
        {QStringLiteral("label"), label},
        {QStringLiteral("steps_executed"), results.size()},
        {QStringLiteral("results"), results},
        {QStringLiteral("duration_frames"), dur},
        {QStringLiteral("duration_sec"), dur / currentFps()},
    });
}

// ── Project & Sequences ────────────────────────────────────────────────────

RpcResult McpDispatcher::handleProjectState()
{
    return handleEditorStatus();
}

RpcResult McpDispatcher::handleProjectNew(const QJsonObject &params)
{
    const QString profileId = params.value(QStringLiteral("profile_id")).toString();
    if (!profileId.isEmpty() && ProfileRepository::get()->profileExists(profileId)) {
        pCore->setCurrentProfile(profileId);
    }
    if (pCore->window()) {
        pCore->projectManager()->newFile(profileId, false);
    } else {
        pCore->projectItemModel()->clean();
        auto undoStack = std::make_shared<DocUndoStack>(nullptr);
        auto *doc = new KdenliveDoc(undoStack, {2, 2}, nullptr);
        pCore->projectManager()->testSetDocument(doc);
        pCore->projectManager()->updateTimeline(false, QString(), QString(), QDateTime::currentDateTime(), false);
        auto tl = doc->getTimeline(doc->uuid());
        if (!tl) {
            return RpcResult::failure(kErrInternal, QStringLiteral("Failed to initialize headless timeline."));
        }
        pCore->projectManager()->testSetActiveTimeline(tl);
    }
    return handleEditorStatus();
}

RpcResult McpDispatcher::handleProjectOpen(const QJsonObject &params)
{
    const QString path = params.value(QStringLiteral("path")).toString();
    if (path.isEmpty() || !QFileInfo::exists(path)) {
        return RpcResult::failure(kErrInvalidParams, QStringLiteral("Project file not found: %1").arg(path));
    }
    if (pCore->window()) {
        pCore->projectManager()->openFile(QUrl::fromLocalFile(path));
    } else {
        pCore->projectManager()->doOpenFileHeadless(QUrl::fromLocalFile(path));
    }
    return handleEditorStatus();
}

RpcResult McpDispatcher::handleProjectSave(const QJsonObject &params)
{
    const QString path = params.value(QStringLiteral("path")).toString();
    bool ok = false;
    if (path.isEmpty()) {
        ok = pCore->projectManager()->saveFile();
    } else if (pCore->window()) {
        ok = pCore->projectManager()->saveFileAs(path, true, false);
    } else {
        ok = pCore->projectManager()->testSaveFileAs(path);
    }
    if (!ok) {
        return RpcResult::failure(kErrInternal, QStringLiteral("Failed to save project to %1").arg(path));
    }
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("path"), path}});
}

RpcResult McpDispatcher::handleProjectSetProfile(const QJsonObject &params)
{
    const QString profileId = params.value(QStringLiteral("profile_id")).toString();
    if (!pCore->setCurrentProfile(profileId)) {
        return RpcResult::failure(kErrInvalidParams, QStringLiteral("Profile not found: %1").arg(profileId));
    }
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("profile_id"), pCore->getCurrentProfilePath()}});
}

RpcResult McpDispatcher::handleProjectSetFloor(const QJsonObject &params)
{
    if (!pCore || !pCore->currentDoc()) {
        return RpcResult::failure(kErrInternal, QStringLiteral("No project is open."));
    }
    const QJsonObject floor{{QStringLiteral("scraps"), params.value(QStringLiteral("scraps")).toArray()}};
    pCore->currentDoc()->setDocumentProperty(QStringLiteral("pixelcut_floor"),
                                             QString::fromUtf8(QJsonDocument(floor).toJson(QJsonDocument::Compact)));
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("floor"), floor}});
}

RpcResult McpDispatcher::handleProjectOtioExport(const QJsonObject &params)
{
    const QString path = params.value(QStringLiteral("path")).toString();
    if (path.isEmpty()) {
        return RpcResult::failure(kErrInvalidParams, QStringLiteral("Missing 'path' for OTIO export."));
    }
    OtioExport exporter;
    exporter.exportFile(path);
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("path"), path}});
}

// ── Bin & Media Assets ─────────────────────────────────────────────────────

RpcResult McpDispatcher::handleBinImportMedia(const QJsonObject &params)
{
    QStringList paths;
    const QJsonArray arr = params.value(QStringLiteral("paths")).toArray();
    for (const auto &v : arr) {
        paths << v.toString();
    }
    if (paths.isEmpty() && params.contains(QStringLiteral("path"))) {
        paths << params.value(QStringLiteral("path")).toString();
    }
    if (paths.isEmpty()) {
        return RpcResult::failure(kErrInvalidParams, QStringLiteral("No media paths supplied."));
    }
    auto model = pCore->projectItemModel();
    const QString parentFolder = params.value(QStringLiteral("folder_id")).toString(model->getRootFolder()->clipId());

    QJsonArray imported;
    for (const QString &filePath : paths) {
        if (!QFileInfo::exists(filePath)) {
            return RpcResult::failure(kErrInvalidParams, QStringLiteral("Media file does not exist: %1").arg(filePath));
        }
        Fun undo = []() { return true; };
        Fun redo = []() { return true; };
        const QString binId = ClipCreator::createClipFromFile(filePath, parentFolder, model, undo, redo);
        if (binId.isEmpty()) {
            return RpcResult::failure(kErrInternal, QStringLiteral("Failed to import clip: %1").arg(filePath));
        }
        pCore->pushUndo(undo, redo, QStringLiteral("MCP: Import %1").arg(QFileInfo(filePath).fileName()));
        imported.append(QJsonObject{
            {QStringLiteral("id"), binId},
            {QStringLiteral("path"), filePath},
            {QStringLiteral("name"), QFileInfo(filePath).fileName()},
        });
    }
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("imported"), imported}});
}

RpcResult McpDispatcher::handleBinList()
{
    auto model = pCore->projectItemModel();
    QJsonArray items;
    for (const QString &bid : model->getAllClipIds()) {
        auto clip = model->getClipByBinID(bid);
        if (!clip) {
            continue;
        }
        items.append(QJsonObject{
            {QStringLiteral("id"), bid},
            {QStringLiteral("name"), clip->name()},
            {QStringLiteral("path"), clip->url()},
            {QStringLiteral("duration_frames"), static_cast<int>(clip->frameDuration())},
            {QStringLiteral("has_audio_and_video"), clip->hasAudioAndVideo()},
            {QStringLiteral("width"), clip->frameSize().width()},
            {QStringLiteral("height"), clip->frameSize().height()},
        });
    }
    return RpcResult::success({{QStringLiteral("items"), items}, {QStringLiteral("count"), items.size()}});
}

RpcResult McpDispatcher::handleBinCreateFolder(const QJsonObject &params)
{
    auto model = pCore->projectItemModel();
    const QString name = params.value(QStringLiteral("name")).toString(QStringLiteral("Folder"));
    const QString parentId = params.value(QStringLiteral("parent_id")).toString(model->getRootFolder()->clipId());
    QString folderId;
    Fun undo = []() { return true; };
    Fun redo = []() { return true; };
    if (!model->requestAddFolder(folderId, name, parentId, undo, redo)) {
        return RpcResult::failure(kErrInternal, QStringLiteral("Failed to create folder."));
    }
    pCore->pushUndo(undo, redo, QStringLiteral("MCP: Create folder %1").arg(name));
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("folder_id"), folderId}, {QStringLiteral("name"), name}});
}

RpcResult McpDispatcher::handleBinCreateColorClip(const QJsonObject &params)
{
    auto model = pCore->projectItemModel();
    QString color = params.value(QStringLiteral("color")).toString(QStringLiteral("0x000000ff"));
    if (color.startsWith(QLatin1Char('#'))) {
        QString hex = color.mid(1);
        if (hex.length() == 6) {
            hex += QStringLiteral("ff");
        }
        color = QStringLiteral("0x%1").arg(hex);
    }
    const int duration = toFrames(params, QStringLiteral("duration_sec"), QStringLiteral("duration_frames"), static_cast<int>(std::llround(currentFps() * 3.0)));
    const QString name = params.value(QStringLiteral("name")).toString(QStringLiteral("Color %1").arg(color));

    std::shared_ptr<Mlt::Producer> prod = std::make_shared<Mlt::Producer>(pCore->getProjectProfile(), "color", color.toUtf8().constData());
    if (!prod || !prod->is_valid()) {
        return RpcResult::failure(kErrInternal, QStringLiteral("Failed to construct MLT color producer."));
    }
    prod->set("length", duration);
    prod->set("out", qMax(0, duration - 1));
    prod->set("kdenlive:clipname", name.toUtf8().constData());

    QString binId;
    Fun undo = []() { return true; };
    Fun redo = []() { return true; };
    if (!model->requestAddBinClip(binId, prod, model->getRootFolder()->clipId(), undo, redo)) {
        return RpcResult::failure(kErrInternal, QStringLiteral("Failed to add color clip to bin."));
    }
    pCore->pushUndo(undo, redo, QStringLiteral("MCP: Create color clip %1").arg(name));
    return RpcResult::success({
        {QStringLiteral("ok"), true},
        {QStringLiteral("bin_id"), binId},
        {QStringLiteral("name"), name},
        {QStringLiteral("duration_frames"), duration},
    });
}

RpcResult McpDispatcher::handleBinDelete(const QJsonObject &params)
{
    // Strictly non-destructive: removes reference from project bin only, never touches disk media.
    const QString binId = params.value(QStringLiteral("bin_id")).toString();
    auto model = pCore->projectItemModel();
    auto item = model->getItemByBinId(binId);
    if (!item) {
        return RpcResult::failure(kErrInvalidParams, QStringLiteral("Bin item not found: %1").arg(binId));
    }
    Fun undo = []() { return true; };
    Fun redo = []() { return true; };
    if (!model->requestBinClipDeletion(item, undo, redo)) {
        return RpcResult::failure(kErrInternal, QStringLiteral("Failed to remove bin item: %1").arg(binId));
    }
    pCore->pushUndo(undo, redo, QStringLiteral("MCP: Remove bin clip %1").arg(binId));
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("removed_bin_id"), binId}, {QStringLiteral("disk_file_preserved"), true}});
}

// ── Tracks ─────────────────────────────────────────────────────────────────

RpcResult McpDispatcher::handleTrackAdd(const QJsonObject &params)
{
    auto tl = activeTimeline();
    if (!tl) {
        return RpcResult::failure(kErrInternal, QStringLiteral("No active timeline."));
    }
    const bool isAudio = params.value(QStringLiteral("kind")).toString(QStringLiteral("video")).compare(QLatin1String("audio"), Qt::CaseInsensitive) == 0;
    const QString name = params.value(QStringLiteral("name")).toString();
    int tid = -1;
    if (!tl->requestTrackInsertion(-1, tid, name, isAudio)) {
        return RpcResult::failure(kErrInternal, QStringLiteral("Failed to add track."));
    }
    return RpcResult::success({
        {QStringLiteral("ok"), true},
        {QStringLiteral("track_id"), tid},
        {QStringLiteral("tag"), tl->getTrackTagById(tid)},
        {QStringLiteral("kind"), isAudio ? QStringLiteral("audio") : QStringLiteral("video")},
    });
}

RpcResult McpDispatcher::handleTrackRemove(const QJsonObject &params)
{
    auto tl = activeTimeline();
    if (!tl) {
        return RpcResult::failure(kErrInternal, QStringLiteral("No active timeline."));
    }
    const int tid = resolveTrackId(tl, params.value(QStringLiteral("track_id")));
    if (tid < 0 || !tl->requestTrackDeletion(tid)) {
        return RpcResult::failure(kErrInvalidParams, QStringLiteral("Failed to delete track."));
    }
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("removed_track_id"), tid}});
}

RpcResult McpDispatcher::handleTrackConfigure(const QJsonObject &params)
{
    auto tl = activeTimeline();
    if (!tl) {
        return RpcResult::failure(kErrInternal, QStringLiteral("No active timeline."));
    }
    const int tid = resolveTrackId(tl, params.value(QStringLiteral("track_id")));
    if (tid < 0) {
        return RpcResult::failure(kErrInvalidParams, QStringLiteral("Track not found."));
    }
    if (params.contains(QStringLiteral("name")) && !params.value(QStringLiteral("name")).isNull()) {
        tl->setTrackName(tid, params.value(QStringLiteral("name")).toString());
    }
    if (params.contains(QStringLiteral("locked")) && !params.value(QStringLiteral("locked")).isNull()) {
        tl->lockTrack(tid, params.value(QStringLiteral("locked")).toBool());
    }
    if (params.contains(QStringLiteral("hidden")) && !params.value(QStringLiteral("hidden")).isNull()) {
        tl->setTrackProperty(tid, QStringLiteral("hide"), params.value(QStringLiteral("hidden")).toBool() ? QStringLiteral("1") : QStringLiteral("0"));
    }
    if (params.contains(QStringLiteral("muted")) && !params.value(QStringLiteral("muted")).isNull()) {
        tl->setTrackProperty(tid, QStringLiteral("hide"), params.value(QStringLiteral("muted")).toBool() ? QStringLiteral("2") : QStringLiteral("0"));
    }
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("track_id"), tid}, {QStringLiteral("tag"), tl->getTrackTagById(tid)}});
}

// ── Timeline Editing ───────────────────────────────────────────────────────

RpcResult McpDispatcher::handleTimelineActive()
{
    auto tl = activeTimeline();
    if (!tl) {
        return RpcResult::failure(kErrInternal, QStringLiteral("No active timeline."));
    }
    QJsonArray tracksArr;
    for (int tid : tl->getAllTracksIds()) {
        tracksArr.append(QJsonObject{
            {QStringLiteral("id"), tid},
            {QStringLiteral("tag"), tl->getTrackTagById(tid)},
            {QStringLiteral("name"), tl->getTrackFullName(tid)},
            {QStringLiteral("kind"), tl->isAudioTrack(tid) ? QStringLiteral("audio") : QStringLiteral("video")},
            {QStringLiteral("locked"), tl->trackIsLocked(tid)},
        });
    }
    QJsonArray clipsArr;
    const auto items = tl->getItemsInRange(-1, 0, -1, false);
    for (int cid : items) {
        if (!tl->isClip(cid)) {
            continue;
        }
        const int pos = tl->getClipPosition(cid);
        const int dur = tl->getClipPlaytime(cid);
        clipsArr.append(QJsonObject{
            {QStringLiteral("id"), cid},
            {QStringLiteral("bin_id"), tl->getClipBinId(cid)},
            {QStringLiteral("name"), tl->getClipName(cid)},
            {QStringLiteral("track_id"), tl->getClipTrackId(cid)},
            {QStringLiteral("start_frame"), pos},
            {QStringLiteral("duration_frames"), dur},
            {QStringLiteral("in_frame"), tl->getClipIn(cid)},
            {QStringLiteral("speed"), tl->getClipSpeed(cid)},
        });
    }
    return RpcResult::success({
        {QStringLiteral("fps"), currentFps()},
        {QStringLiteral("duration_frames"), tl->duration()},
        {QStringLiteral("duration_sec"), tl->duration() / currentFps()},
        {QStringLiteral("tracks"), tracksArr},
        {QStringLiteral("clips"), clipsArr},
    });
}

RpcResult McpDispatcher::handleClipInsert(const QJsonObject &params)
{
    auto tl = activeTimeline();
    if (!tl) {
        return RpcResult::failure(kErrInternal, QStringLiteral("No active timeline."));
    }
    const QString binId = params.value(QStringLiteral("bin_id")).toString();
    if (binId.isEmpty() || !pCore->projectItemModel()->hasClip(binId)) {
        return RpcResult::failure(kErrInvalidParams, QStringLiteral("Bin clip not found: %1").arg(binId));
    }
    const int tid = resolveTrackId(tl, params.value(QStringLiteral("track_id")), false);
    if (tid < 0) {
        return RpcResult::failure(kErrInvalidParams, QStringLiteral("Target track not found."));
    }
    const int pos = toFrames(params, QStringLiteral("position_sec"), QStringLiteral("position_frame"), tl->duration());
    int cid = -1;
    if (!tl->requestClipInsertion(binId, tid, pos, cid, true, false, false)) {
        return RpcResult::failure(kErrInternal, QStringLiteral("Failed to insert clip %1 onto track %2 at frame %3.").arg(binId).arg(tid).arg(pos));
    }
    if (params.contains(QStringLiteral("out_sec")) || params.contains(QStringLiteral("out_frame"))) {
        const int inF = toFrames(params, QStringLiteral("in_sec"), QStringLiteral("in_frame"), 0);
        const int outF = toFrames(params, QStringLiteral("out_sec"), QStringLiteral("out_frame"), tl->getClipPlaytime(cid));
        const int desiredLen = qMax(1, outF - inF);
        tl->requestItemResize(cid, desiredLen, true, true);
    }
    return RpcResult::success({
        {QStringLiteral("ok"), true},
        {QStringLiteral("clip_id"), cid},
        {QStringLiteral("track_id"), tid},
        {QStringLiteral("start_frame"), tl->getClipPosition(cid)},
        {QStringLiteral("duration_frames"), tl->getClipPlaytime(cid)},
    });
}

RpcResult McpDispatcher::handleClipMove(const QJsonObject &params)
{
    auto tl = activeTimeline();
    if (!tl) {
        return RpcResult::failure(kErrInternal, QStringLiteral("No active timeline."));
    }
    const int cid = params.value(QStringLiteral("clip_id")).toInt(-1);
    if (!tl->isClip(cid)) {
        return RpcResult::failure(kErrInvalidParams, QStringLiteral("Timeline clip not found: %1").arg(cid));
    }
    const int tid = params.contains(QStringLiteral("track_id")) && !params.value(QStringLiteral("track_id")).isNull()
                        ? resolveTrackId(tl, params.value(QStringLiteral("track_id")))
                        : tl->getClipTrackId(cid);
    const int pos = toFrames(params, QStringLiteral("position_sec"), QStringLiteral("position_frame"), tl->getClipPosition(cid));
    Fun undo = []() { return true; };
    Fun redo = []() { return true; };
    auto res = tl->requestClipMove(cid, tid, pos, true, true, true, true, undo, redo);
    if (res != TimelineModel::MoveSuccess) {
        return RpcResult::failure(kErrInternal, QStringLiteral("Failed to move clip %1.").arg(cid));
    }
    pCore->pushUndo(undo, redo, QStringLiteral("MCP: Move clip %1").arg(cid));
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("clip_id"), cid}, {QStringLiteral("track_id"), tid}, {QStringLiteral("start_frame"), tl->getClipPosition(cid)}});
}

RpcResult McpDispatcher::handleClipTrim(const QJsonObject &params)
{
    auto tl = activeTimeline();
    if (!tl) {
        return RpcResult::failure(kErrInternal, QStringLiteral("No active timeline."));
    }
    const int cid = params.value(QStringLiteral("clip_id")).toInt(-1);
    if (!tl->isClip(cid)) {
        return RpcResult::failure(kErrInvalidParams, QStringLiteral("Timeline clip not found: %1").arg(cid));
    }
    const int size = toFrames(params, QStringLiteral("duration_sec"), QStringLiteral("duration_frames"),
                              toFrames(params, QStringLiteral("out_sec"), QStringLiteral("out_frame"), tl->getClipPlaytime(cid)));
    const bool right = params.value(QStringLiteral("right")).toBool(true);
    const int newSize = tl->requestItemResize(cid, qMax(1, size), right, true);
    if (newSize < 0) {
        return RpcResult::failure(kErrInternal, QStringLiteral("Failed to resize clip %1.").arg(cid));
    }
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("clip_id"), cid}, {QStringLiteral("duration_frames"), newSize}});
}

RpcResult McpDispatcher::handleClipSplit(const QJsonObject &params)
{
    auto tl = activeTimeline();
    if (!tl) {
        return RpcResult::failure(kErrInternal, QStringLiteral("No active timeline."));
    }
    const int cid = params.value(QStringLiteral("clip_id")).toInt(-1);
    const int pos = toFrames(params, QStringLiteral("position_sec"), QStringLiteral("position_frame"), -1);
    if (!tl->isClip(cid) || pos < 0) {
        return RpcResult::failure(kErrInvalidParams, QStringLiteral("Invalid clip_id or split position."));
    }
    if (!TimelineFunctions::requestClipCut(tl, cid, pos)) {
        return RpcResult::failure(kErrInternal, QStringLiteral("Failed to split clip %1 at frame %2.").arg(cid).arg(pos));
    }
    const int rightCid = tl->getClipByStartPosition(tl->getClipTrackId(cid), pos);
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("left_clip_id"), cid}, {QStringLiteral("right_clip_id"), rightCid}, {QStringLiteral("cut_frame"), pos}});
}

RpcResult McpDispatcher::handleClipDelete(const QJsonObject &params)
{
    auto tl = activeTimeline();
    if (!tl) {
        return RpcResult::failure(kErrInternal, QStringLiteral("No active timeline."));
    }
    const int cid = params.value(QStringLiteral("clip_id")).toInt(-1);
    if (!tl->isItem(cid)) {
        return RpcResult::failure(kErrInvalidParams, QStringLiteral("Timeline item not found: %1").arg(cid));
    }
    if (!tl->requestItemDeletion(cid, true)) {
        return RpcResult::failure(kErrInternal, QStringLiteral("Failed to delete clip %1.").arg(cid));
    }
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("removed_clip_id"), cid}});
}

RpcResult McpDispatcher::handleClipSetSpeed(const QJsonObject &params)
{
    auto tl = activeTimeline();
    if (!tl) {
        return RpcResult::failure(kErrInternal, QStringLiteral("No active timeline."));
    }
    const int cid = params.value(QStringLiteral("clip_id")).toInt(-1);
    const double speedFactor = params.value(QStringLiteral("speed")).toDouble(1.0);
    const bool pitch = params.value(QStringLiteral("pitch_compensate")).toBool(true);
    if (!tl->requestClipTimeWarp(cid, speedFactor * 100.0, pitch, true)) {
        return RpcResult::failure(kErrInternal, QStringLiteral("Failed to timewarp clip %1.").arg(cid));
    }
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("clip_id"), cid}, {QStringLiteral("speed"), speedFactor}});
}

RpcResult McpDispatcher::handleClipGroup(const QJsonObject &params)
{
    auto tl = activeTimeline();
    if (!tl) {
        return RpcResult::failure(kErrInternal, QStringLiteral("No active timeline."));
    }
    std::unordered_set<int> ids;
    for (const auto &v : params.value(QStringLiteral("clip_ids")).toArray()) {
        ids.insert(v.toInt());
    }
    const bool ungroup = params.value(QStringLiteral("ungroup")).toBool(false);
    if (ungroup) {
        const bool ok = tl->requestClipsUngroup(ids, true);
        return ok ? RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("ungrouped"), true}})
                  : RpcResult::failure(kErrInternal, QStringLiteral("Failed to ungroup clips."));
    }
    const int gid = tl->requestClipsGroup(ids, true);
    if (gid < 0) {
        return RpcResult::failure(kErrInternal, QStringLiteral("Failed to group clips."));
    }
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("group_id"), gid}});
}

RpcResult McpDispatcher::handleTimelineGapEdit(const QJsonObject &params)
{
    auto tl = activeTimeline();
    if (!tl) {
        return RpcResult::failure(kErrInternal, QStringLiteral("No active timeline."));
    }
    const QString action = params.value(QStringLiteral("action")).toString(QStringLiteral("remove"));
    const int pos = toFrames(params, QStringLiteral("position_sec"), QStringLiteral("position_frame"), 0);
    const int dur = toFrames(params, QStringLiteral("duration_sec"), QStringLiteral("duration_frames"), static_cast<int>(currentFps()));
    Fun undo = []() { return true; };
    Fun redo = []() { return true; };
    bool ok = false;
    if (action == QLatin1String("insert")) {
        ok = TimelineFunctions::requestInsertSpace(tl, QPoint(pos, pos + dur), undo, redo);
    } else {
        ok = TimelineFunctions::removeSpace(tl, QPoint(pos, pos + dur), undo, redo);
    }
    if (!ok) {
        return RpcResult::failure(kErrInternal, QStringLiteral("Failed gap edit (%1).").arg(action));
    }
    pCore->pushUndo(undo, redo, QStringLiteral("MCP: %1 space").arg(action));
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("action"), action}});
}

RpcResult McpDispatcher::handleTimelineSetZone(const QJsonObject &params)
{
    if (!pCore->currentDoc()) {
        return RpcResult::failure(kErrInternal, QStringLiteral("No active document."));
    }
    const int inF = toFrames(params, QStringLiteral("in_sec"), QStringLiteral("in_frame"), 0);
    const int outF = toFrames(params, QStringLiteral("out_sec"), QStringLiteral("out_frame"), 0);
    pCore->currentDoc()->setZone(pCore->currentTimelineId(), inF, outF);
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("zone_in_frame"), inF}, {QStringLiteral("zone_out_frame"), outF}});
}

RpcResult McpDispatcher::handleTimelineSeek(const QJsonObject &params)
{
    const int pos = toFrames(params, QStringLiteral("position_sec"), QStringLiteral("position_frame"), 0);
    if (pCore->monitorManager()) {
        pCore->seekMonitor(Kdenlive::ProjectMonitor, pos);
    }
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("playhead_frame"), pos}});
}

// ── Dynamic Catalog Introspection ──────────────────────────────────────────

RpcResult McpDispatcher::handleCatalogSearchEffects(const QJsonObject &params)
{
    const QString query = params.value(QStringLiteral("query")).toString().toLower();
    const int limit = qMax(1, params.value(QStringLiteral("limit")).toInt(25));
    const auto all = EffectsRepository::get()->getNames();
    QJsonArray matches;
    for (const auto &pair : all) {
        const QString &id = pair.first;
        const QString &name = pair.second;
        const QString desc = EffectsRepository::get()->getDescription(id);
        if (query.isEmpty() || id.toLower().contains(query) || name.toLower().contains(query) || desc.toLower().contains(query)) {
            matches.append(QJsonObject{
                {QStringLiteral("id"), id},
                {QStringLiteral("name"), name},
                {QStringLiteral("description"), desc},
                {QStringLiteral("is_audio"), EffectsRepository::get()->isAudioEffect(id)},
            });
            if (matches.size() >= limit) {
                break;
            }
        }
    }
    return RpcResult::success({{QStringLiteral("query"), query}, {QStringLiteral("count"), matches.size()}, {QStringLiteral("matches"), matches}});
}

RpcResult McpDispatcher::handleCatalogGetEffectSchema(const QJsonObject &params)
{
    const QString id = params.value(QStringLiteral("effect_id")).toString();
    if (!EffectsRepository::get()->exists(id)) {
        return RpcResult::failure(kErrInvalidParams, QStringLiteral("Effect not found: %1").arg(id));
    }
    return RpcResult::success(domEffectToSchema(id, EffectsRepository::get()->getName(id), EffectsRepository::get()->getDescription(id),
                                                EffectsRepository::get()->getXml(id)));
}

RpcResult McpDispatcher::handleCatalogSearchTransitions(const QJsonObject &params)
{
    const QString query = params.value(QStringLiteral("query")).toString().toLower();
    const int limit = qMax(1, params.value(QStringLiteral("limit")).toInt(25));
    const auto all = TransitionsRepository::get()->getNames();
    QJsonArray matches;
    for (const auto &pair : all) {
        const QString &id = pair.first;
        const QString &name = pair.second;
        if (query.isEmpty() || id.toLower().contains(query) || name.toLower().contains(query)) {
            matches.append(domEffectToSchema(id, name, TransitionsRepository::get()->getDescription(id), TransitionsRepository::get()->getXml(id)));
            if (matches.size() >= limit) {
                break;
            }
        }
    }
    return RpcResult::success({{QStringLiteral("query"), query}, {QStringLiteral("matches"), matches}});
}

RpcResult McpDispatcher::handleCatalogRenderPresets()
{
    QJsonArray presets;
    for (const QString &name : RenderPresetRepository::get()->getAllPresets()) {
        presets.append(name);
    }
    return RpcResult::success({{QStringLiteral("presets"), presets}, {QStringLiteral("count"), presets.size()}});
}

// ── Effects, Recipes & Fades ───────────────────────────────────────────────

static std::shared_ptr<EffectStackModel> resolveStack(const std::shared_ptr<TimelineItemModel> &tl, const QJsonObject &params)
{
    const QString targetType = params.value(QStringLiteral("target_type")).toString(QStringLiteral("clip")).toLower();
    if (targetType == QLatin1String("master") || targetType == QLatin1String("sequence")) {
        return tl ? tl->getMasterEffectStackModel() : nullptr;
    }
    if (targetType == QLatin1String("track")) {
        return tl ? tl->getTrackEffectStackModel(params.value(QStringLiteral("target_id")).toInt(-1)) : nullptr;
    }
    if (targetType == QLatin1String("bin")) {
        const QString bid = params.value(QStringLiteral("target_id")).toString();
        return pCore->getItemEffectStack(pCore->currentTimelineId(), static_cast<int>(KdenliveObjectType::BinClip), bid.toInt());
    }
    return tl ? tl->getClipEffectStack(params.value(QStringLiteral("target_id")).toInt(-1)) : nullptr;
}

RpcResult McpDispatcher::handleEffectAdd(const QJsonObject &params)
{
    auto tl = activeTimeline();
    auto stack = resolveStack(tl, params);
    if (!stack) {
        return RpcResult::failure(kErrInvalidParams, QStringLiteral("Target effect stack not found."));
    }
    const QString effectId = params.value(QStringLiteral("effect_id")).toString();
    if (!EffectsRepository::get()->exists(effectId)) {
        return RpcResult::failure(kErrInvalidParams, QStringLiteral("Effect '%1' is not installed in EffectsRepository.").arg(effectId));
    }
    stringMap effParams;
    const QJsonObject pObj = params.value(QStringLiteral("params")).toObject();
    for (auto it = pObj.begin(); it != pObj.end(); ++it) {
        effParams.insert(it.key(), it.value().toVariant().toString());
    }
    if (!stack->appendEffect(effectId, false, effParams)) {
        return RpcResult::failure(kErrInternal, QStringLiteral("Failed to append effect '%1'.").arg(effectId));
    }
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("effect_id"), effectId}, {QStringLiteral("effect_names"), stack->effectNames()}});
}

RpcResult McpDispatcher::handleEffectUpdate(const QJsonObject &params)
{
    auto stack = resolveStack(activeTimeline(), params);
    if (!stack) {
        return RpcResult::failure(kErrInvalidParams, QStringLiteral("Target effect stack not found."));
    }
    const QString effectId = params.value(QStringLiteral("effect_instance_id")).toString();
    auto model = stack->getAssetModelById(effectId);
    if (!model) {
        return RpcResult::failure(kErrInvalidParams, QStringLiteral("Effect '%1' not found on target.").arg(effectId));
    }
    const QJsonObject pObj = params.value(QStringLiteral("params")).toObject();
    for (auto it = pObj.begin(); it != pObj.end(); ++it) {
        model->setParameter(it.key(), it.value().toVariant().toString(), true);
    }
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("effect_id"), effectId}});
}

RpcResult McpDispatcher::handleEffectRemove(const QJsonObject &params)
{
    auto stack = resolveStack(activeTimeline(), params);
    if (!stack) {
        return RpcResult::failure(kErrInvalidParams, QStringLiteral("Target effect stack not found."));
    }
    const QString effectId = params.value(QStringLiteral("effect_instance_id")).toString();
    const int row = stack->effectRow(effectId);
    if (row < 0) {
        return RpcResult::failure(kErrInvalidParams, QStringLiteral("Effect '%1' not found in stack.").arg(effectId));
    }
    stack->setActiveEffect(row);
    stack->removeCurrentEffect();
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("removed_effect_id"), effectId}});
}

RpcResult McpDispatcher::handleEffectApplyStyleRecipe(const QJsonObject &params)
{
    const QString style = params.value(QStringLiteral("style")).toString().trimmed().toLower();
    auto stack = resolveStack(activeTimeline(), params);
    if (!stack) {
        return RpcResult::failure(kErrInvalidParams, QStringLiteral("Target effect stack not found."));
    }
    McpUndoMacro macro(pCore->undoStack(), QStringLiteral("Apply style recipe %1").arg(style));
    QJsonArray applied;

    auto tryAdd = [&](const QString &eid, const stringMap &p) {
        if (EffectsRepository::get()->exists(eid) && stack->appendEffect(eid, false, p)) {
            applied.append(eid);
            return true;
        }
        return false;
    };

    if (style.contains(QLatin1String("noir"))) {
        if (!tryAdd(QStringLiteral("avfilter.colorchannelmixer"),
                    {{QStringLiteral("av.rr"), QStringLiteral("0.42")}, {QStringLiteral("av.rg"), QStringLiteral("0.48")}, {QStringLiteral("av.rb"), QStringLiteral("0.10")},
                     {QStringLiteral("av.gr"), QStringLiteral("0.42")}, {QStringLiteral("av.gg"), QStringLiteral("0.48")}, {QStringLiteral("av.gb"), QStringLiteral("0.10")},
                     {QStringLiteral("av.br"), QStringLiteral("0.42")}, {QStringLiteral("av.bg"), QStringLiteral("0.48")}, {QStringLiteral("av.bb"), QStringLiteral("0.10")}})) {
            tryAdd(QStringLiteral("greyscale"), {});
        }
        tryAdd(QStringLiteral("avfilter.eq"),
               {{QStringLiteral("av.contrast"), QStringLiteral("1.42")}, {QStringLiteral("av.brightness"), QStringLiteral("-0.05")},
                {QStringLiteral("av.gamma"), QStringLiteral("0.90")}, {QStringLiteral("av.saturation"), QStringLiteral("0.0")}});
        tryAdd(QStringLiteral("vignette"), {{QStringLiteral("radius"), QStringLiteral("0.48")}, {QStringLiteral("smooth"), QStringLiteral("0.65")}});
        tryAdd(QStringLiteral("avfilter.noise"), {{QStringLiteral("av.alls"), QStringLiteral("9")}, {QStringLiteral("av.allf"), QStringLiteral("t+u")}});
    } else if (style.contains(QLatin1String("teal")) || style.contains(QLatin1String("cinematic"))) {
        tryAdd(QStringLiteral("avfilter.colorbalance"),
               {{QStringLiteral("av.rs"), QStringLiteral("-0.08")}, {QStringLiteral("av.bs"), QStringLiteral("0.12")},
                {QStringLiteral("av.rh"), QStringLiteral("0.10")}, {QStringLiteral("av.bh"), QStringLiteral("-0.08")}});
        tryAdd(QStringLiteral("vignette"), {{QStringLiteral("radius"), QStringLiteral("0.55")}, {QStringLiteral("smooth"), QStringLiteral("0.75")}});
    } else {
        return RpcResult::failure(kErrInvalidParams, QStringLiteral("Unknown C++ style recipe '%1'. Use effect.add for arbitrary effects.").arg(style));
    }

    macro.commit();
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("style"), style}, {QStringLiteral("applied_effects"), applied}});
}

RpcResult McpDispatcher::handleFadeApply(const QJsonObject &params)
{
    auto tl = activeTimeline();
    if (!tl) {
        return RpcResult::failure(kErrInternal, QStringLiteral("No active timeline."));
    }
    const int cid = params.value(QStringLiteral("clip_id")).toInt(-1);
    auto stack = tl->getClipEffectStack(cid);
    if (!stack) {
        return RpcResult::failure(kErrInvalidParams, QStringLiteral("Clip %1 not found.").arg(cid));
    }
    const QString fadeType = params.value(QStringLiteral("fade_type")).toString(QStringLiteral("fade_to_black")).toLower();
    const int dur = qMax(1, toFrames(params, QStringLiteral("duration_sec"), QStringLiteral("duration_frames"), static_cast<int>(currentFps())));
    const bool fromStart = (fadeType == QLatin1String("fade_from_black") || fadeType == QLatin1String("fadein"));
    const bool isAudio = (fadeType == QLatin1String("fadein") || fadeType == QLatin1String("fadeout"));
    if (!stack->adjustFadeLength(dur, fromStart, isAudio, !isAudio, true)) {
        return RpcResult::failure(kErrInternal, QStringLiteral("Failed to apply fade %1 to clip %2.").arg(fadeType).arg(cid));
    }
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("clip_id"), cid}, {QStringLiteral("fade_type"), fadeType}, {QStringLiteral("duration_frames"), dur}});
}

// ── Transitions & Mixes ────────────────────────────────────────────────────

RpcResult McpDispatcher::handleMixCreate(const QJsonObject &params)
{
    auto tl = activeTimeline();
    if (!tl) {
        return RpcResult::failure(kErrInternal, QStringLiteral("No active timeline."));
    }
    const int clipB = params.value(QStringLiteral("clip_b_id")).toInt(params.value(QStringLiteral("clip_id")).toInt(-1));
    const QString mixId = params.value(QStringLiteral("transition_id")).toString(QStringLiteral("luma"));
    if (!tl->mixClip(clipB, mixId, -1)) {
        return RpcResult::failure(kErrInternal, QStringLiteral("Failed to create mix on clip %1.").arg(clipB));
    }
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("clip_id"), clipB}, {QStringLiteral("transition_id"), mixId}});
}

RpcResult McpDispatcher::handleMixRemove(const QJsonObject &params)
{
    auto tl = activeTimeline();
    if (!tl) {
        return RpcResult::failure(kErrInternal, QStringLiteral("No active timeline."));
    }
    const int cid = params.value(QStringLiteral("clip_id")).toInt(params.value(QStringLiteral("mix_id")).toInt(-1));
    if (!tl->removeMix(cid)) {
        return RpcResult::failure(kErrInternal, QStringLiteral("Failed to remove mix for clip %1.").arg(cid));
    }
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("clip_id"), cid}});
}

RpcResult McpDispatcher::handleCompositionAdd(const QJsonObject &params)
{
    auto tl = activeTimeline();
    if (!tl) {
        return RpcResult::failure(kErrInternal, QStringLiteral("No active timeline."));
    }
    const QString transId = params.value(QStringLiteral("transition_id")).toString(QStringLiteral("qtblend"));
    const int tid = resolveTrackId(tl, params.value(QStringLiteral("b_track")), false);
    const int pos = toFrames(params, QStringLiteral("start_sec"), QStringLiteral("start_frame"), 0);
    const int len = qMax(1, toFrames(params, QStringLiteral("duration_sec"), QStringLiteral("duration_frames"), static_cast<int>(currentFps())));
    int cid = -1;
    if (!tl->requestCompositionInsertion(transId, tid, pos, len, nullptr, cid, true)) {
        return RpcResult::failure(kErrInternal, QStringLiteral("Failed to insert composition %1.").arg(transId));
    }
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("composition_id"), cid}, {QStringLiteral("transition_id"), transId}});
}

// ── Titles, Subtitles, Guides, Markers ─────────────────────────────────────

RpcResult McpDispatcher::handleTitleCreate(const QJsonObject &params)
{
    auto model = pCore->projectItemModel();
    const QString text = params.value(QStringLiteral("text")).toString();
    const int dur = qMax(1, toFrames(params, QStringLiteral("duration_sec"), QStringLiteral("duration_frames"), static_cast<int>(currentFps() * 4.0)));
    const QSize sz = pCore->getCurrentFrameSize();
    const QString xmlData = params.value(QStringLiteral("xmldata")).toString().isEmpty()
                                ? QStringLiteral("<kdenlivetitle duration=\"%1\" LC_NUMERIC=\"C\" width=\"%2\" height=\"%3\" out=\"%4\">"
                                                 "<item type=\"QGraphicsTextItem\" z-index=\"0\"><position x=\"%5\" y=\"%6\"/>"
                                                 "<content font=\"Sans Serif\" font-pixel-size=\"72\" font-color=\"255,255,255,255\" alignment=\"4\">%7</content>"
                                                 "</item><startviewport rect=\"0,0,%2,%3\"/><endviewport rect=\"0,0,%2,%3\"/><background color=\"0,0,0,0\"/></kdenlivetitle>")
                                      .arg(dur)
                                      .arg(sz.width())
                                      .arg(sz.height())
                                      .arg(dur - 1)
                                      .arg(sz.width() / 6)
                                      .arg(sz.height() / 2 - 40)
                                      .arg(text.toHtmlEscaped())
                                : params.value(QStringLiteral("xmldata")).toString();
    std::unordered_map<QString, QString> props{{QStringLiteral("xmldata"), xmlData}};
    const QString bid = ClipCreator::createTitleClip(props, dur, QStringLiteral("Title: %1").arg(text.left(24)), model->getRootFolder()->clipId(), model);
    if (bid.isEmpty()) {
        return RpcResult::failure(kErrInternal, QStringLiteral("Failed to create title clip."));
    }
    return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("bin_id"), bid}, {QStringLiteral("duration_frames"), dur}});
}

RpcResult McpDispatcher::handleSubtitleEdit(const QJsonObject &params)
{
    auto tl = activeTimeline();
    if (!tl) {
        return RpcResult::failure(kErrInternal, QStringLiteral("No active timeline."));
    }
    auto subModel = tl->hasSubtitleModel() ? tl->getSubtitleModel() : tl->createSubtitleModel();
    if (!subModel) {
        return RpcResult::failure(kErrInternal, QStringLiteral("Subtitle model unavailable."));
    }
    const QString action = params.value(QStringLiteral("action")).toString(QStringLiteral("list")).toLower();
    if (action == QLatin1String("list")) {
        return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("subtitles"), subModel->toJson()}});
    }
    if (action == QLatin1String("add")) {
        const double startSec = params.value(QStringLiteral("start_sec")).toDouble(0.0);
        const double endSec = params.value(QStringLiteral("end_sec")).toDouble(startSec + 2.0);
        const QString text = params.value(QStringLiteral("text")).toString();
        SubtitleEvent ev;
        ev.setEndTime(GenTime(endSec));
        ev.setText(text);
        Fun undo = []() { return true; };
        Fun redo = []() { return true; };
        if (!subModel->addSubtitle({0, GenTime(startSec)}, ev, undo, redo)) {
            return RpcResult::failure(kErrInternal, QStringLiteral("Failed to add subtitle."));
        }
        pCore->pushUndo(undo, redo, QStringLiteral("MCP: Add subtitle"));
        return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("subtitles"), subModel->toJson()}});
    }
    if (action == QLatin1String("remove")) {
        const int sid = params.value(QStringLiteral("subtitle_id")).toInt(-1);
        if (!subModel->removeSubtitle(sid)) {
            return RpcResult::failure(kErrInvalidParams, QStringLiteral("Subtitle %1 not found.").arg(sid));
        }
        return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("removed_id"), sid}});
    }
    return RpcResult::failure(kErrInvalidParams, QStringLiteral("Unsupported subtitle action: %1").arg(action));
}

RpcResult McpDispatcher::handleGuideManage(const QJsonObject &params)
{
    auto tl = activeTimeline();
    auto guides = tl ? tl->getGuideModel() : nullptr;
    if (!guides) {
        return RpcResult::failure(kErrInternal, QStringLiteral("Guide model unavailable."));
    }
    const QString action = params.value(QStringLiteral("action")).toString(QStringLiteral("list")).toLower();
    if (action == QLatin1String("list")) {
        return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("guides"), QJsonDocument::fromJson(guides->toJson().toUtf8()).array()}});
    }
    if (action == QLatin1String("add")) {
        const int pos = toFrames(params, QStringLiteral("position_sec"), QStringLiteral("position_frame"), 0);
        const QString comment = params.value(QStringLiteral("comment")).toString();
        const int cat = params.value(QStringLiteral("category")).toInt(0);
        guides->addMarker(GenTime(pos, currentFps()), comment, cat);
        return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("frame"), pos}, {QStringLiteral("comment"), comment}});
    }
    if (action == QLatin1String("remove")) {
        const int pos = toFrames(params, QStringLiteral("position_sec"), QStringLiteral("position_frame"), 0);
        guides->removeMarker(GenTime(pos, currentFps()));
        return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("frame"), pos}});
    }
    return RpcResult::failure(kErrInvalidParams, QStringLiteral("Unsupported guide action: %1").arg(action));
}

RpcResult McpDispatcher::handleMarkerManage(const QJsonObject &params)
{
    const QString bid = params.value(QStringLiteral("bin_id")).toString();
    auto clip = pCore->projectItemModel()->getClipByBinID(bid);
    if (!clip || !clip->markerModel()) {
        return RpcResult::failure(kErrInvalidParams, QStringLiteral("Bin clip not found: %1").arg(bid));
    }
    auto markers = clip->markerModel();
    const QString action = params.value(QStringLiteral("action")).toString(QStringLiteral("list")).toLower();
    if (action == QLatin1String("list")) {
        return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("markers"), QJsonDocument::fromJson(markers->toJson().toUtf8()).array()}});
    }
    if (action == QLatin1String("add")) {
        const int pos = toFrames(params, QStringLiteral("position_sec"), QStringLiteral("position_frame"), 0);
        const QString comment = params.value(QStringLiteral("comment")).toString();
        markers->addMarker(GenTime(pos, currentFps()), comment, params.value(QStringLiteral("category")).toInt(0));
        return RpcResult::success({{QStringLiteral("ok"), true}, {QStringLiteral("frame"), pos}});
    }
    return RpcResult::failure(kErrInvalidParams, QStringLiteral("Unsupported marker action: %1").arg(action));
}

// ── Direct MLT WYSIWYG Frame Grabber & Render ──────────────────────────────

RpcResult McpDispatcher::handlePreviewFrame(const QJsonObject &params)
{
    auto tl = activeTimeline();
    if (!tl || !tl->tractor()) {
        return RpcResult::failure(kErrInternal, QStringLiteral("No active MLT tractor for preview."));
    }
    const int frameIdx = toFrames(params, QStringLiteral("timecode"), QStringLiteral("frame"), 0);
    const int maxW = qMax(64, params.value(QStringLiteral("max_width")).toInt(960));

    Mlt::Tractor *tractor = tl->tractor();
    tractor->seek(frameIdx);
    std::unique_ptr<Mlt::Frame> frame(tractor->get_frame());
    if (!frame || !frame->is_valid()) {
        return RpcResult::failure(kErrInternal, QStringLiteral("MLT failed to render frame %1.").arg(frameIdx));
    }
    mlt_image_format fmt = mlt_image_rgba;
    int w = pCore->getCurrentFrameSize().width();
    int h = pCore->getCurrentFrameSize().height();
    uint8_t *imgBuf = frame->get_image(fmt, w, h, 0);
    if (!imgBuf || w <= 0 || h <= 0) {
        return RpcResult::failure(kErrInternal, QStringLiteral("MLT returned empty RGBA buffer for frame %1.").arg(frameIdx));
    }

    QImage img(imgBuf, w, h, w * 4, QImage::Format_RGBA8888);
    QImage out = (w > maxW) ? img.scaledToWidth(maxW, Qt::SmoothTransformation) : img.copy();

    QByteArray pngBytes;
    QBuffer buf(&pngBytes);
    buf.open(QIODevice::WriteOnly);
    out.save(&buf, "PNG");

    return RpcResult::success({
        {QStringLiteral("ok"), true},
        {QStringLiteral("frame"), frameIdx},
        {QStringLiteral("time_sec"), frameIdx / currentFps()},
        {QStringLiteral("width"), out.width()},
        {QStringLiteral("height"), out.height()},
        {QStringLiteral("mime_type"), QStringLiteral("image/png")},
        {QStringLiteral("size_bytes"), static_cast<int>(pngBytes.size())},
        {QStringLiteral("image_base64"), QString::fromLatin1(pngBytes.toBase64())},
    });
}

RpcResult McpDispatcher::handleRenderStart(const QJsonObject &params)
{
    const QString outPath = params.value(QStringLiteral("output_path")).toString();
    if (outPath.isEmpty()) {
        return RpcResult::failure(kErrInvalidParams, QStringLiteral("Missing 'output_path'."));
    }
    const QString presetName = params.value(QStringLiteral("preset")).toString(QStringLiteral("MP4-H264/AAC"));
    RenderRequest request;
    request.setOutputFile(outPath);
    request.loadPresetParams(presetName);
    request.setDelayedRendering(false);
    request.setProxyRendering(false);
    request.setEmbedSubtitles(false);
    request.setTwoPass(false);
    request.setAudioFilePerTrack(false);

    if (params.contains(QStringLiteral("start")) || params.contains(QStringLiteral("end"))) {
        const int inF = toFrames(params, QStringLiteral("start"), QStringLiteral("start_frame"), -1);
        const int outF = toFrames(params, QStringLiteral("end"), QStringLiteral("end_frame"), -1);
        request.setBounds(inF, outF);
    }

    const auto jobs = request.process();
    if (!request.errorMessages().isEmpty() || jobs.empty()) {
        return RpcResult::failure(kErrInternal, QStringLiteral("RenderRequest failed: %1").arg(request.errorMessages().join(QLatin1String("; "))));
    }

    const bool wait = params.value(QStringLiteral("wait")).toBool(true);
    for (const auto &job : jobs) {
        const QStringList args = RenderRequest::argsByJob(job, false);
        const QString renderer = KdenliveSettings::kdenliverendererpath();
        if (wait) {
            const int rc = QProcess::execute(renderer, args);
            if (rc != 0) {
                return RpcResult::failure(kErrInternal, QStringLiteral("kdenlive_render exited with code %1").arg(rc));
            }
        } else {
            if (!QProcess::startDetached(renderer, args)) {
                return RpcResult::failure(kErrInternal, QStringLiteral("Failed to launch kdenlive_render."));
            }
        }
    }
    Q_EMIT notificationReady(QStringLiteral("render.finished"), {{QStringLiteral("output_path"), outPath}, {QStringLiteral("status"), QStringLiteral("completed")}});
    return RpcResult::success({
        {QStringLiteral("ok"), true},
        {QStringLiteral("output_path"), outPath},
        {QStringLiteral("preset"), presetName},
        {QStringLiteral("status"), wait ? QStringLiteral("completed") : QStringLiteral("running")},
    });
}

} // namespace PixelCutMcp
