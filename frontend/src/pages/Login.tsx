import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { api, session } from "../lib/api";
import { Button, ErrorNote, Field } from "../ui";

export function Login({ onSignedIn }: { onSignedIn: () => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const login = useMutation({
    mutationFn: () =>
      api.post<{ access_token: string }>(
        "/auth/login",
        new URLSearchParams({ username: email, password }),
      ),
    onSuccess: (t) => {
      session.set(t.access_token);
      onSignedIn();
    },
  });
  return (
    <main className="grid min-h-screen place-items-center p-6">
      <form
        className="w-full max-w-sm space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          login.mutate();
        }}
      >
        <div className="mb-6">
          <h1>ModelPulse</h1>
          <p className="text-muted mt-1.5">Sign in to monitor your models.</p>
        </div>
        <Field
          label="Email"
          type="email"
          autoComplete="username"
          required
          value={email}
          onChange={(e) => setEmail(e.target.value)}
        />
        <Field
          label="Password"
          type="password"
          autoComplete="current-password"
          required
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
        <ErrorNote error={login.error} />
        <Button type="submit" variant="primary" className="w-full" busy={login.isPending}>
          Sign in
        </Button>
        <p className="text-muted text-[13px]">An administrator creates accounts in Settings.</p>
      </form>
    </main>
  );
}
