import type { Component } from 'svelte'
import type { RouteKind } from '../core/router.ts'
import GroupCard from '../views/GroupCard.svelte'
import Home from '../views/Home.svelte'

/** Every module receives the stable ID of the slot it is mounted in. */
export type ModuleComponent = Component<{ slotId: string }>
export type ModuleLoader = () => Promise<{ default: ModuleComponent }>

const ready = (component: ModuleComponent): ModuleLoader => () => Promise.resolve({ default: component })

/** Ship Home first. Load the room views and their editor together on first use. */
export const ROUTE_MODULES: Record<RouteKind, ModuleLoader> = {
  home: ready(Home),
  room: import.meta.env.VITE_PANEL_CONTROLS === '1'
    ? () => import('../views/ConnectedRoom.svelte')
    : () => import('../views/Room.svelte'),
  diagnostics: () => import('../views/Diagnostics.svelte'),
}

/** Slot features, by stable feature ID. Each has its own loader and its own boundary. */
export const FEATURE_MODULES: Record<string, ModuleLoader> = {
  'home.group': ready(GroupCard),
}

export function featureLoader(featureId: string): ModuleLoader {
  return FEATURE_MODULES[featureId] ?? (() => Promise.reject(new Error('unknown feature')))
}
