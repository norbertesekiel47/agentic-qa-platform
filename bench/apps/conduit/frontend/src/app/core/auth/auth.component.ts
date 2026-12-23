import { ChangeDetectionStrategy, Component, DestroyRef, inject, OnInit, signal } from '@angular/core';
import { Validators, FormGroup, FormControl, ReactiveFormsModule } from '@angular/forms';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { ListErrorsComponent } from '../../shared/components/list-errors.component';
import { Errors } from '../models/errors.model';
import { UserService } from './services/user.service';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { benchFlag } from '../../bench/flags';

interface AuthForm {
  email: FormControl<string>;
  password: FormControl<string>;
  username?: FormControl<string>;
}

@Component({
  selector: 'app-auth-page',
  templateUrl: './auth.component.html',
  imports: [RouterLink, ListErrorsComponent, ReactiveFormsModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export default class AuthComponent implements OnInit {
  authType = '';
  title = '';
  errors = signal<Errors>({ errors: {} });
  isSubmitting = signal(false);
  authForm: FormGroup<AuthForm>;
  destroyRef = inject(DestroyRef);

  constructor(
    private readonly route: ActivatedRoute,
    private readonly router: Router,
    private readonly userService: UserService,
  ) {
    this.authForm = new FormGroup<AuthForm>({
      email: new FormControl('', {
        validators: [Validators.required],
        nonNullable: true,
      }),
      password: new FormControl('', {
        validators: [Validators.required],
        nonNullable: true,
      }),
    });
  }

  ngOnInit(): void {
    this.authType = this.route.snapshot.url.at(-1)!.path;
    this.title = this.authType === 'login' ? 'Sign in' : 'Sign up';
    if (this.authType === 'register') {
      this.authForm.addControl(
        'username',
        new FormControl('', {
          validators: [Validators.required],
          nonNullable: true,
        }),
      );
    }
  }

  submitForm(): void {
    this.isSubmitting.set(true);
    this.errors.set({ errors: {} });

    let observable =
      this.authType === 'login'
        ? this.userService.login(this.authForm.value as { email: string; password: string })
        : this.userService.register(
            this.authForm.value as {
              email: string;
              password: string;
              username: string;
            },
          );

    observable.pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
      next: () => {
        // conduit-bug-007 (ADR-0022 flag): only signing in goes on to the home page, so a
        // visitor who has just signed up stays on the form.
        if (benchFlag('7djr') && this.authType !== 'login') return;
        void this.router.navigate(['/']);
      },
      error: err => {
        if (benchFlag('po8i')) {
          // conduit-bug-022 (ADR-0022 flag): the username field is marked as touched first, but only
          // the sign-up form has one, so on sign-in this throws before the error is set.
          this.isSubmitting.set(false);
          this.authForm.controls.username!.markAsTouched();
        }
        if (benchFlag('2e0l') && this.authType === 'login' && err.status === 401) {
          // conduit-bug-023 (ADR-0022 flag): a refused sign-in is taken for a session that ran out,
          // so the visitor goes to the home page, as after logging out, and no error is set.
          void this.router.navigate(['/']);
          return;
        }
        this.errors.set(err);
        this.isSubmitting.set(false);
      },
    });
  }
}
