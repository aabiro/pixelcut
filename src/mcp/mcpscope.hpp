/*
    SPDX-FileCopyrightText: 2026 PixelEnhance Labs
    SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
*/

#pragma once

#include <QString>
#include <QStringList>
#include <atomic>
#include <memory>

class DocUndoStack;

namespace PixelCutMcp {

/**
 * @brief RAII scope active during every MCP JSON-RPC mutation.
 *
 * Interactive modal call-sites can check McpAutomationScope::isActive() to resolve
 * prompts deterministically and emit structured warnings instead of blocking the event loop.
 */
class McpAutomationScope
{
public:
    explicit McpAutomationScope(QString policy = QStringLiteral("auto_accept"));
    ~McpAutomationScope();

    McpAutomationScope(const McpAutomationScope &) = delete;
    McpAutomationScope &operator=(const McpAutomationScope &) = delete;

    static bool isActive();
    static QString currentPolicy();
    static void addWarning(const QString &warning);
    static QStringList takeWarnings();

private:
    static std::atomic<int> s_depth;
    QString m_prevPolicy;
};

/**
 * @brief RAII atomic macro transaction over Kdenlive's DocUndoStack.
 *
 * Groups an arbitrary multi-step AI edit plan into a single Cmd+Z / Ctrl+Z undo entry.
 * If commit() is not called before destruction, the macro is closed and immediately undone
 * so partial failures never corrupt timeline invariants.
 */
class McpUndoMacro
{
public:
    McpUndoMacro(std::shared_ptr<DocUndoStack> stack, const QString &label);
    ~McpUndoMacro();

    McpUndoMacro(const McpUndoMacro &) = delete;
    McpUndoMacro &operator=(const McpUndoMacro &) = delete;

    void commit();

private:
    std::shared_ptr<DocUndoStack> m_stack;
    int m_initialIndex{0};
    bool m_committed{false};
    bool m_active{false};
};

} // namespace PixelCutMcp
