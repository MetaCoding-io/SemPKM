/**
 * Shared CodeMirror 6 Core bundle entry point.
 *
 * Bundled once into codemirror-core.min.js (exposing window.CM_Core) so
 * codemirror-markdown.min.js and codemirror-sparql.min.js share a single
 * @codemirror/state / @codemirror/view / @codemirror/language / @lezer/*
 * singleton without duplicating ~400KB of core runtime code.
 */
import * as cmState from '@codemirror/state';
import * as cmView from '@codemirror/view';
import * as cmLanguage from '@codemirror/language';
import * as cmAutocomplete from '@codemirror/autocomplete';
import * as cmCommands from '@codemirror/commands';
import * as cmSearch from '@codemirror/search';
import * as cmLint from '@codemirror/lint';
import * as lezerCommon from '@lezer/common';
import * as lezerHighlight from '@lezer/highlight';
import * as lezerLr from '@lezer/lr';
import * as codemirrorPkg from 'codemirror';

export {
  cmState,
  cmView,
  cmLanguage,
  cmAutocomplete,
  cmCommands,
  cmSearch,
  cmLint,
  lezerCommon,
  lezerHighlight,
  lezerLr,
  codemirrorPkg,
};

// Direct package lookup table used by esbuild external shims in language bundles
export const packages = {
  '@codemirror/state': cmState,
  '@codemirror/view': cmView,
  '@codemirror/language': cmLanguage,
  '@codemirror/autocomplete': cmAutocomplete,
  '@codemirror/commands': cmCommands,
  '@codemirror/search': cmSearch,
  '@codemirror/lint': cmLint,
  '@lezer/common': lezerCommon,
  '@lezer/highlight': lezerHighlight,
  '@lezer/lr': lezerLr,
  'codemirror': codemirrorPkg,
};
