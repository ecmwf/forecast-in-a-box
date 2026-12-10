/*
 * (C) Copyright 2026- ECMWF and individual contributors.
 *
 * This software is licensed under the terms of the Apache Licence Version 2.0
 * which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
 * In applying this licence, ECMWF does not waive the privileges and immunities
 * granted to it by virtue of its status as an intergovernmental organisation nor
 * does it submit to any jurisdiction.
 */

import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate } from '@tanstack/react-router'
import { useTranslation } from 'react-i18next'
import { Package } from 'lucide-react'
import { FableBuilderHeader } from './FableBuilderHeader'
import { WorkbenchShelfBanner } from './WorkbenchShelfBanner'
import { BlockPalette } from './layout/BlockPalette'
import { ConfigPanel } from './layout/ConfigPanel'
import { MobileLayout } from './layout/MobileLayout'
import { ThreeColumnLayout } from './layout/ThreeColumnLayout'
import { FableGraphCanvas } from './graph-mode/FableGraphCanvas'
import { ReviewStep as ReviewStepComponent } from './review/ReviewStep'
import { TemplateParamsDialog } from './TemplateParamsDialog'
import type { ReactNode } from 'react'
import type { TFunction } from 'i18next'
import type {
  BlockFactoryCatalogue,
  FableBuilderV1,
} from '@/api/types/fable.types'
import type { TemplateParameters } from '@/features/fable-builder/utils/template-parameters'
import { SubmitRunDialog } from '@/features/executions/components/SubmitRunDialog'
import { deriveTemplateParameters } from '@/features/fable-builder/utils/template-parameters'
import { useAllGlyphs } from '@/features/fable-builder/hooks/useAllGlyphs'
import { useLoadWorkflowFile } from '@/features/fable-builder/hooks/useLoadWorkflowFile'
import { useFileDrop } from '@/hooks/useFileDrop'
import { FileDropOverlay } from '@/components/base/FileDropOverlay'
import { useURLStateSync } from '@/features/fable-builder/hooks/useURLStateSync'
import {
  readDraft,
  useDraftPersistence,
} from '@/features/fable-builder/hooks/useDraftPersistence'
import { useViewportFill } from '@/hooks/useViewportFill'
import { useFableBuilderStore } from '@/features/fable-builder/stores/fableBuilderStore'
import { useTutorialsStore } from '@/stores/tutorialsStore'
import { shelveBenchIfDirty } from '@/features/fable-builder/stores/workbenchShelfStore'
import { hasUnterminatedGlyph } from '@/features/fable-builder/utils/glyph-display'
import { decodeFableFromURL } from '@/features/fable-builder/utils/url-state'
import {
  dropBlockErrors,
  staleBlockIds,
} from '@/features/fable-builder/utils/stale-validation'
import { useDebounce } from '@/hooks/useDebounce'
import { useMedia } from '@/hooks/useMedia'
import { GlyphProvider } from '@/features/fable-builder/context/GlyphContext'
import { LoadingSpinner } from '@/components/common/LoadingSpinner'
import { toValidationState } from '@/api/types/fable.types'
import {
  useBlockCatalogue,
  useFable,
  useFableRetrieve,
  useFableValidation,
} from '@/api/hooks/useFable'
import { useTemplateExampleValues } from '@/api/hooks/usePlugins'
import { H2, P } from '@/components/base/typography'
import { Button } from '@/components/ui/button'
import { useAuth } from '@/features/auth/AuthContext'
import { useUser } from '@/hooks/useUser'
import { ApiClientError } from '@/api/client'
import { showToast } from '@/lib/toast'

/**
 * Extract a user-friendly error message from a validation error
 */
function getValidationErrorMessage(
  error: Error,
  t: TFunction<['configure', 'common']>,
): string {
  // Check if it's an ApiClientError with details
  if (error instanceof ApiClientError) {
    const details = error.details
    if (details && typeof details === 'object') {
      // Try to extract validation details from the response
      const detailObj = details as Record<string, unknown>
      if (detailObj.detail) {
        // FastAPI validation error format
        if (Array.isArray(detailObj.detail)) {
          return detailObj.detail
            .map(
              (d: { msg?: string; loc?: Array<string> }) => d.msg ?? String(d),
            )
            .join('. ')
        }
        return String(detailObj.detail)
      }
    }
    // Fall back to status-based message
    if (error.status === 422) {
      return t('page.validationError422')
    }
    if (error.status !== undefined && error.status >= 500) {
      return t('page.validationError5xx', { status: error.status })
    }
  }
  return error.message || t('page.validationErrorGeneric')
}

interface FableBuilderPageProps {
  fableId?: string
  encodedState?: string
  /** Open fableId as a template: fork (create-on-save) and prefill example values */
  templateMode?: boolean
  /** Owning plugin ("store:local") for the example-values lookup */
  templatePlugin?: string
  /** Template display name for the example-values lookup */
  templateName?: string
  /** Explicit blank-canvas intent; unsaved bench work parks on the shelf. */
  fresh?: boolean
  /** One-shot `?loaded`: a file is on the bench; asks for its missing glyphs, then strips. */
  loaded?: boolean
  /** One-shot `?tour=` launch; the param is stripped on start. */
  tour?: 'first-run'
}

export function FableBuilderPage({
  fableId,
  encodedState,
  templateMode = false,
  templatePlugin,
  templateName,
  fresh = false,
  loaded = false,
  tour,
}: FableBuilderPageProps) {
  const { t } = useTranslation(['configure', 'common'])
  const navigate = useNavigate()
  useEffect(() => {
    if (tour === undefined) return
    useTutorialsStore.getState().start('configure-first-run')
    void navigate({
      to: '/configure',
      search: (prev) => ({ ...prev, tour: undefined }),
      replace: true,
    })
  }, [tour, navigate])
  const canvasFill = useViewportFill(true, { insetPx: 0 })
  const fable = useFableBuilderStore((state) => state.fable)
  const setFable = useFableBuilderStore((state) => state.setFable)
  const newFable = useFableBuilderStore((state) => state.newFable)
  const setFableName = useFableBuilderStore((state) => state.setFableName)
  const updateBlockConfigBatch = useFableBuilderStore(
    (state) => state.updateBlockConfigBatch,
  )
  const setLocalGlyph = useFableBuilderStore((state) => state.setLocalGlyph)
  const step = useFableBuilderStore((state) => state.step)
  const isDirty = useFableBuilderStore((state) => state.isDirty)
  const storeFableId = useFableBuilderStore((state) => state.fableId)
  const submitDialogOpen = useFableBuilderStore(
    (state) => state.submitDialogOpen,
  )
  const submitDialogMode = useFableBuilderStore(
    (state) => state.submitDialogMode,
  )
  const setSubmitDialogOpen = useFableBuilderStore(
    (state) => state.setSubmitDialogOpen,
  )
  const setValidationState = useFableBuilderStore(
    (state) => state.setValidationState,
  )
  const setIsValidating = useFableBuilderStore((state) => state.setIsValidating)

  const initializedRef = useRef(false)
  // Payload arrivals park dirty bench work first; false until that ran.
  const [arrivalReady, setArrivalReady] = useState(
    () => !(fableId || encodedState || templateMode || fresh),
  )
  const [templateInitialized, setTemplateInitialized] = useState(false)
  const [templateParamsDone, setTemplateParamsDone] = useState(false)
  // Set after "Load config"; resolved into loadedParams once glyphs are known
  const [loadedCheckPending, setLoadedCheckPending] = useState(false)
  const [loadedParams, setLoadedParams] = useState<TemplateParameters | null>(
    null,
  )
  // A file loaded before arrival gets the same check as "Load workflow".
  useEffect(() => {
    if (!loaded) return
    setLoadedCheckPending(true)
    void navigate({
      from: '/configure',
      to: '/configure',
      search: (prev) => ({ ...prev, loaded: undefined }),
      replace: true,
    })
  }, [loaded, navigate])

  // A workflow file dropped while editing replaces the bench like "Load workflow".
  const loadWorkflowFile = useLoadWorkflowFile()
  const fileDrop = useFileDrop(
    step === 'edit'
      ? (file) =>
          void loadWorkflowFile(file).then((ok) => {
            if (ok) setLoadedCheckPending(true)
          })
      : undefined,
  )
  const benchHasBlocks = Object.keys(fable.blocks).length > 0

  // Auto-persist the workbench to localStorage
  useDraftPersistence()

  // Incoming payloads replace the bench immediately; dirty work parks on the shelf.
  useEffect(() => {
    if (arrivalReady) return
    // Returning to the template already forked resumes it (canvas, then cold draft).
    if (templateMode && fableId) {
      const state = useFableBuilderStore.getState()
      if (
        state.forkParentId === fableId &&
        Object.keys(state.fable.blocks).length > 0
      ) {
        initializedRef.current = true
        setTemplateParamsDone(true)
        setArrivalReady(true)
        return
      }
      const draft = readDraft()
      if (
        Object.keys(state.fable.blocks).length === 0 &&
        draft?.forkParentId === fableId &&
        Object.keys(draft.fable.blocks).length > 0
      ) {
        setFable(draft.fable, draft.fableId)
        if (draft.fableName) setFableName(draft.fableName)
        useFableBuilderStore.setState({
          isDirty: true,
          forkParentId: draft.forkParentId,
          ...(draft.fableVersion && { fableVersion: draft.fableVersion }),
        })
        initializedRef.current = true
        setTemplateParamsDone(true)
        setArrivalReady(true)
        return
      }
    }
    const incoming = encodedState ? decodeFableFromURL(encodedState) : null
    const { shelved, evicted } = shelveBenchIfDirty(incoming)
    if (evicted) showToast.warning(t('configure:shelf.evicted'))
    if (shelved) showToast.info(t('configure:shelf.setAside'))
    setArrivalReady(true)
    // Mount-scoped, like the payload props themselves.
  }, [])

  // Held back until the arrival parked the bench — payloads must not land early.
  useURLStateSync({
    encodedState: fableId ? undefined : encodedState,
    enabled: !fableId && arrivalReady,
  })

  // lg, matching the geo viewer: portrait tablets get sheets, not a ~200px canvas.
  const isDesktop = useMedia('(min-width: 1024px)')

  const {
    data: catalogue,
    isLoading: catalogueLoading,
    refetch: refetchCatalogue,
  } = useBlockCatalogue()
  const {
    data: existingFable,
    isLoading: fableLoading,
    error: fableError,
  } = useFable(fableId ?? null)
  const { data: fableRetrieveData } = useFableRetrieve(fableId ?? null)

  // Coalesce keystrokes: toValidationState rebuilds nested objects, so a
  // per-keystroke validation would re-render every canvas node.
  const debouncedFable = useDebounce(fable, 300)

  // Skip validation while any `${` is unterminated — backend 500s on Jinja
  // parse errors; keepPreviousData retains the last successful resolution.
  const fableHasOpenGlyph = useMemo(() => {
    for (const block of Object.values(debouncedFable.blocks)) {
      for (const val of Object.values(block.configuration_values)) {
        if (hasUnterminatedGlyph(val)) return true
      }
    }
    for (const val of Object.values(debouncedFable.local_glyphs ?? {})) {
      if (hasUnterminatedGlyph(val)) return true
    }
    return false
  }, [debouncedFable])

  const {
    data: validationResult,
    isLoading: isValidating,
    isFetching: isRevalidating,
    isPlaceholderData: isStaleValidation,
    error: validationError,
  } = useFableValidation(debouncedFable, !fableHasOpenGlyph)
  // The fable the last real (non-placeholder) result was computed for.
  const validatedFableRef = useRef<FableBuilderV1 | null>(null)

  // Fresh intent: reset now — also mid-session; dirty work parks on the shelf.
  useEffect(() => {
    if (!fresh || !arrivalReady) return
    const { shelved, evicted } = shelveBenchIfDirty()
    if (evicted) showToast.warning(t('configure:shelf.evicted'))
    if (shelved) showToast.info(t('configure:shelf.setAside'))
    newFable()
    initializedRef.current = true
  }, [fresh, arrivalReady, newFable, t])

  // Initialize fable state - only runs once per mount.
  useEffect(() => {
    if (initializedRef.current) return
    // The arrival must park the bench before anything may load.
    if (!arrivalReady) return

    // Template mode: fork — load the template's builder without adopting its
    // identity, so saving creates a new blueprint (parent_id = the template).
    if (templateMode && fableId) {
      if (!existingFable) return
      setFable(existingFable, null)
      useFableBuilderStore.setState({
        forkParentId: fableId,
        ...(fableRetrieveData?.display_name && {
          fableName: fableRetrieveData.display_name,
        }),
      })
      initializedRef.current = true
      setTemplateInitialized(true)
      return
    }

    // Plain visit: resume the live session, or silently cold-boot restore it.
    if (!fableId && !encodedState) {
      if (
        Object.keys(useFableBuilderStore.getState().fable.blocks).length > 0
      ) {
        initializedRef.current = true
        return
      }
      const draft = readDraft()
      if (draft && Object.keys(draft.fable.blocks).length > 0) {
        setFable(draft.fable, draft.fableId)
        if (draft.fableName) setFableName(draft.fableName)
        useFableBuilderStore.setState({
          isDirty: true,
          ...(draft.fableVersion && { fableVersion: draft.fableVersion }),
          ...(draft.forkParentId && { forkParentId: draft.forkParentId }),
        })
        initializedRef.current = true
        return
      }
      newFable()
      initializedRef.current = true
      return
    }

    if (fableId && existingFable) {
      setFable(existingFable, fableId)
      // Restore saved metadata from backend without marking dirty
      if (fableRetrieveData) {
        useFableBuilderStore.setState({
          fableVersion: fableRetrieveData.version,
          ...(fableRetrieveData.display_name && {
            fableName: fableRetrieveData.display_name,
          }),
        })
      }
      initializedRef.current = true
    } else if (!fableId && encodedState) {
      // URL state sync will handle this case
      initializedRef.current = true
    }
  }, [
    fableId,
    existingFable,
    fableRetrieveData,
    encodedState,
    templateMode,
    arrivalReady,
  ])

  // Template mode: collect parameters via a dialog once builder + examples
  // are ready, then overlay values (mirrors the backend's ingest overlay).
  const examplesQuery = useTemplateExampleValues(
    templateMode ? templatePlugin : undefined,
    templateMode ? templateName : undefined,
  )
  const templateExamples = examplesQuery.data
  const { glyphs: knownGlyphs, isLoading: knownGlyphsLoading } = useAllGlyphs()

  // Settled when fetched/errored — or unfetchable (deep link without params)
  const examplesSettled =
    !templatePlugin ||
    !templateName ||
    examplesQuery.isFetched ||
    examplesQuery.isError

  // Derive once from the freshly-forked builder, with intrinsics/globals
  // subtracted so the dialog never asks for e.g. ${runId}.
  const templateParams = useMemo(() => {
    if (!templateInitialized || knownGlyphsLoading) return null
    return deriveTemplateParameters(
      useFableBuilderStore.getState().fable,
      new Set(knownGlyphs.map((glyph) => glyph.name)),
    )
  }, [templateInitialized, knownGlyphs, knownGlyphsLoading])

  // Loaded-config counterpart: unresolvable references become dialog inputs
  useEffect(() => {
    if (!loadedCheckPending || knownGlyphsLoading) return
    const params = deriveTemplateParameters(
      useFableBuilderStore.getState().fable,
      new Set(knownGlyphs.map((glyph) => glyph.name)),
    )
    setLoadedParams(params.required.length > 0 ? params : null)
    setLoadedCheckPending(false)
  }, [loadedCheckPending, knownGlyphs, knownGlyphsLoading])

  function handleLoadedParamsApply(values: Record<string, string>) {
    for (const [key, value] of Object.entries(values)) {
      if (value !== '') setLocalGlyph(key, value)
    }
    setLoadedParams(null)
  }

  function applyTemplateExampleValues() {
    if (!templateExamples) return
    const { blocks } = useFableBuilderStore.getState().fable
    for (const [blockId, inputs] of Object.entries(
      templateExamples.example_values,
    )) {
      if (blockId in blocks)
        updateBlockConfigBatch(
          blockId,
          Object.fromEntries(
            Object.entries(inputs).map(([optId, inp]) => [
              optId,
              inp.example_value,
            ]),
          ),
        )
    }
  }

  function handleTemplateApply(values: Record<string, string>) {
    applyTemplateExampleValues()
    for (const [key, value] of Object.entries(values)) {
      if (value !== '') setLocalGlyph(key, value)
    }
    setTemplateParamsDone(true)
    showToast.success(t('template.applied'))
  }

  function handleTemplateSkip() {
    applyTemplateExampleValues()
    for (const [key, inp] of Object.entries(
      templateExamples?.example_glyphs ?? {},
    )) {
      setLocalGlyph(key, inp.example_value)
    }
    setTemplateParamsDone(true)
    showToast.info(t('template.prefilled'))
  }

  const templateHasParams =
    templateParams !== null &&
    (templateParams.required.length > 0 ||
      Object.keys(templateParams.prefilled).length > 0)

  const templateDialogOpen =
    templateMode && templateHasParams && examplesSettled && !templateParamsDone

  // Nothing user-facing to ask — apply any examples silently and continue
  useEffect(() => {
    if (!templateMode || templateParamsDone) return
    if (templateParams === null || !examplesSettled || templateHasParams) return
    const { blocks } = useFableBuilderStore.getState().fable
    for (const [blockId, inputs] of Object.entries(
      templateExamples?.example_values ?? {},
    )) {
      if (blockId in blocks)
        updateBlockConfigBatch(
          blockId,
          Object.fromEntries(
            Object.entries(inputs).map(([optId, inp]) => [
              optId,
              inp.example_value,
            ]),
          ),
        )
    }
    for (const [key, inp] of Object.entries(
      templateExamples?.example_glyphs ?? {},
    )) {
      setLocalGlyph(key, inp.example_value)
    }
    setTemplateParamsDone(true)
    if (templateExamples) showToast.info(t('template.prefilled'))
  }, [
    templateMode,
    templateParamsDone,
    templateParams,
    examplesSettled,
    templateHasParams,
    templateExamples,
    updateBlockConfigBatch,
    setLocalGlyph,
    t,
  ])

  useEffect(() => {
    if (templateMode && examplesQuery.isError) {
      showToast.warning(t('template.examplesUnavailable'))
    }
  }, [templateMode, examplesQuery.isError, t])

  // Sync React Query validation state → Zustand store for sibling components
  useEffect(() => {
    setIsValidating(isValidating || isRevalidating)
  }, [isValidating, isRevalidating, setIsValidating])

  useEffect(() => {
    if (!validationResult) return
    const state = toValidationState(validationResult, debouncedFable, catalogue)
    if (!isStaleValidation || validatedFableRef.current === null) {
      validatedFableRef.current = debouncedFable
      setValidationState(state)
      return
    }
    // Placeholder (previous) result: drop what it says about edited blocks.
    setValidationState(
      dropBlockErrors(
        state,
        staleBlockIds(validatedFableRef.current, debouncedFable),
      ),
    )
  }, [
    catalogue,
    debouncedFable,
    validationResult,
    isStaleValidation,
    setValidationState,
  ])

  if (catalogueLoading || (fableId && fableLoading)) {
    return (
      <div className="flex min-h-100 items-center justify-center">
        <LoadingSpinner size="lg" />
      </div>
    )
  }

  if (fableId && fableError) {
    const isNotFound =
      fableError instanceof ApiClientError && fableError.status === 404
    return (
      <div className="flex min-h-100 flex-col items-center justify-center gap-4">
        <P className="text-lg font-medium">
          {isNotFound ? t('page.notFoundTitle') : t('page.loadFailedTitle')}
        </P>
        <P className="text-muted-foreground">
          {isNotFound ? t('page.notFoundDescription') : fableError.message}
        </P>
        <Button
          variant="outline"
          nativeButton={false}
          render={<Link to="/overview" />}
        >
          {t('page.backToDashboard')}
        </Button>
      </div>
    )
  }

  if (!catalogue) {
    return (
      <div className="flex min-h-100 flex-col items-center justify-center gap-4">
        <P className="text-danger">{t('page.catalogueLoadFailed')}</P>
        <Button variant="outline" onClick={() => refetchCatalogue()}>
          {t('common:retry')}
        </Button>
      </div>
    )
  }

  return (
    <GlyphProvider>
      {/* Measured height — survives banner dismissal (no chrome calc). */}
      <div
        ref={canvasFill.ref}
        className="flex min-w-0 flex-col"
        style={{ height: canvasFill.height ?? 'calc(100vh - 7rem)' }}
      >
        <FableBuilderHeader
          fableId={templateMode ? undefined : fableId}
          catalogue={catalogue}
          onConfigLoaded={() => setLoadedCheckPending(true)}
          validationFailure={
            validationError
              ? getValidationErrorMessage(validationError, t)
              : null
          }
        />

        <WorkbenchShelfBanner />

        <div
          className="relative flex min-h-0 min-w-0 flex-1 overflow-hidden"
          data-testid="builder-drop-area"
          {...fileDrop.dropHandlers}
        >
          {step === 'edit' ? (
            <EditStep catalogue={catalogue} isDesktop={isDesktop} />
          ) : (
            <ReviewStepComponent catalogue={catalogue} />
          )}
          {fileDrop.isDragOver && (
            <FileDropOverlay
              label={t(benchHasBlocks ? 'page.dropReplace' : 'page.dropOpen')}
              detail={
                benchHasBlocks && isDirty ? t('page.dropSetAside') : undefined
              }
              className="z-50 rounded-none"
            />
          )}
        </div>
      </div>

      {/* Lives here, not inside ReviewStep, so "Run Once" can open it straight
          from the edit canvas without first routing through the review page. */}
      <SubmitRunDialog
        open={submitDialogOpen}
        onOpenChange={setSubmitDialogOpen}
        fable={fable}
        fableId={storeFableId}
        initialMode={submitDialogMode}
      />

      {templateMode && templateParams && (
        <TemplateParamsDialog
          open={templateDialogOpen}
          params={templateParams}
          baseFable={fable}
          examples={templateExamples}
          onApply={handleTemplateApply}
          onSkip={handleTemplateSkip}
          catalogue={catalogue}
        />
      )}

      {loadedParams && (
        <TemplateParamsDialog
          open
          params={loadedParams}
          baseFable={fable}
          examples={undefined}
          onApply={handleLoadedParamsApply}
          onSkip={() => setLoadedParams(null)}
          title={t('template.dialog.missingVarsTitle')}
          description={t('template.dialog.missingVarsDescription')}
          catalogue={catalogue}
          scopeSelectable
        />
      )}
    </GlyphProvider>
  )
}

interface EditStepProps {
  catalogue: BlockFactoryCatalogue
  isDesktop: boolean
}

function EditStep({ catalogue, isDesktop }: EditStepProps): ReactNode {
  const { t } = useTranslation('configure')
  const { authType } = useAuth()
  const { data: user } = useUser()

  if (Object.keys(catalogue).length === 0) {
    const canManagePlugins = authType === 'anonymous' || user?.is_superuser
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-4 p-8">
        <Package className="h-12 w-12 text-muted-foreground" />
        <div className="max-w-md text-center">
          <H2 className="text-lg font-semibold">{t('page.noPluginsTitle')}</H2>
          <P className="mt-1 text-muted-foreground">
            {t('page.noPluginsDescription')}
          </P>
          {canManagePlugins && (
            <Button
              variant="outline"
              className="mt-4"
              nativeButton={false}
              render={<Link to="/admin/plugins" />}
            >
              {t('page.managePlugins')}
            </Button>
          )}
        </div>
      </div>
    )
  }

  const canvas = <FableGraphCanvas catalogue={catalogue} />

  if (!isDesktop) {
    return <MobileLayout catalogue={catalogue} canvas={canvas} />
  }

  return (
    <ThreeColumnLayout
      leftSidebar={<BlockPalette catalogue={catalogue} />}
      canvas={canvas}
      rightSidebar={<ConfigPanel catalogue={catalogue} />}
    />
  )
}
