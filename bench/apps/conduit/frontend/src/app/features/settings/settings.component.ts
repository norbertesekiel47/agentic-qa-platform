import { ChangeDetectionStrategy, Component, DestroyRef, inject, OnInit, signal } from '@angular/core';
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { Router } from '@angular/router';
import { User } from '../../core/auth/user.model';
import { UserService } from '../../core/auth/services/user.service';
import { ListErrorsComponent } from '../../shared/components/list-errors.component';
import { Errors } from '../../core/models/errors.model';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { benchFlag } from '../../bench/flags';

interface SettingsForm {
  image: FormControl<string>;
  username: FormControl<string>;
  bio: FormControl<string>;
  email: FormControl<string>;
  password: FormControl<string>;
}

@Component({
  selector: 'app-settings-page',
  templateUrl: './settings.component.html',
  imports: [ListErrorsComponent, ReactiveFormsModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export default class SettingsComponent implements OnInit {
  user!: User;
  settingsForm = new FormGroup<SettingsForm>({
    image: new FormControl('', { nonNullable: true }),
    username: new FormControl('', { nonNullable: true }),
    bio: new FormControl('', { nonNullable: true }),
    email: new FormControl('', { nonNullable: true }),
    password: new FormControl('', {
      validators: [Validators.required],
      nonNullable: true,
    }),
  });
  errors = signal<Errors | null>(null);
  isSubmitting = signal(false);
  // conduit-benign-003 (ADR-0022 flag): the button that saves the settings is relabeled.
  readonly saveButtonLabel = benchFlag('5cqy') ? 'Save Changes' : 'Update Settings';
  // conduit-benign-008 (ADR-0022 flag): Log out moves from the bottom of this page to the header.
  readonly logOutHere = !benchFlag('ns03');
  destroyRef = inject(DestroyRef);

  constructor(
    private readonly router: Router,
    private readonly userService: UserService,
  ) {}

  ngOnInit(): void {
    const user = this.userService.getCurrentUserSync();
    if (user) {
      this.settingsForm.patchValue({
        ...user,
        image: user.image ?? '',
        bio: user.bio ?? '',
      });
    }
  }

  logout(): void {
    this.userService.logout();
  }

  submitForm() {
    this.isSubmitting.set(true);

    const payload = { ...this.settingsForm.value };
    if (!payload.password) {
      delete payload.password;
    }

    this.userService
      .update(payload)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: ({ user }) => {
          void this.router.navigate(['/profile/', user.username]);
          if (benchFlag('syj8')) {
            // conduit-bug-009 (ADR-0022 flag): the form takes over the picture the server saved,
            // which is null for a user without one, so this throws after the save has worked.
            this.settingsForm.controls.image.setValue(user.image!.trim());
          }
        },
        error: err => {
          this.errors.set(err);
          this.isSubmitting.set(false);
        },
      });
  }
}
