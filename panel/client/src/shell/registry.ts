import type { Component } from 'svelte'
import type { RouteKind } from '../core/router.ts'
import Home from '../views/Home.svelte'

/** Every module receives the stable ID of the slot it is mounted in. */
export type ModuleComponent = Component<{ slotId: string }>
export type ModuleLoader = () => Promise<{ default: ModuleComponent }>

/** Home is the first paint, so it ships in the entry chunk. Other routes load on demand. */
export const ROUTE_MODULES: Record<RouteKind, ModuleLoader> = {
  home: () => Promise.resolve({ default: Home }),
  rooms: () => import('../views/Rooms.svelte'),
  room: () => import('../views/Room.svelte'),
  feature: () => import('../views/Feature.svelte'),
  diagnostics: () => import('../views/Diagnostics.svelte'),
}

/** Slot features, by stable feature ID. Each has its own loader and its own boundary. */
export const FEATURE_MODULES: Record<string, ModuleLoader> = {
  'fixture.lamp': () => import('../views/LampTile.svelte'),
  'fixture.summary': () => import('../views/SummaryTile.svelte'),
  'fixture.fault-drill': () => import('../views/FaultDrill.svelte'),
}

export function featureLoader(featureId: string): ModuleLoader {
  return FEATURE_MODULES[featureId] ?? (() => Promise.reject(new Error('unknown feature')))
}
