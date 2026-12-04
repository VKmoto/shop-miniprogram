/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_MOCK?: string;
  readonly VITE_MOCK_INIT_DATA?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
